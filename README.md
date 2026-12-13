# Fly on the Wall: v0 (voice + fly motion)

A talking fly on an elevator wall. Everything runs on the **Raspberry Pi 5**: a USB mic for listening, and a **MAX98357A I2S amp** with a small speaker for the voice. A laptop is only needed to SSH in. (It can also act as the speaker; see section 6.)

Contents:
1. [Check the Pi (and keep your old project)](#1-check-the-pi-and-keep-your-old-project)
2. [Wiring](#2-wiring)
3. [Install the software on the Pi](#3-install-the-software-on-the-pi)
4. [Milestone 1: motion only](#4-milestone-1-motion-only)
5. [Milestone 2: text conversation](#5-milestone-2-text-conversation)
6. [Milestone 3/4: voice + choreography](#6-milestones-3-and-4-voice-loop-and-choreography)
7. [Tuning and troubleshooting](#7-tuning-and-troubleshooting)

---

## 1. Check the Pi (and keep your old project)

You probably **don't need to wipe the Pi.** This project lives in its own folder with its own Python virtual environment (`.venv`), so it can't break the old project's packages, and the old one can't break this one.

Plug in the Pi (keyboard and monitor, or SSH) and run:

```bash
cat /etc/os-release | grep PRETTY     # want "Bookworm" (12) or newer
uname -m                              # want "aarch64" (64-bit)
df -h /                               # look at the "Avail" column
```

- **Space:** this project needs about **3 GB** (Python packages about 1.5 GB, Whisper model about 150 MB, Piper voice about 60 MB, plus headroom). With **5 GB or more free**, keep everything.
- **If space is tight**, try these before wiping: `sudo apt clean`, `sudo apt autoremove`, `rm -rf ~/.cache/pip`, and delete big old files you don't need (`du -sh ~/* | sort -h` shows what's big).
- **Wipe only if** the OS is 32-bit (`armv7l`), older than Bookworm, or you can't free about 4 GB. A Pi 5 almost always ships with 64-bit Bookworm, so this is unlikely.

**Running two projects on one Pi.** Only one should run at a time. They might both try to use the mic, the I2C bus, or the servo board. If the old project starts by itself at boot, find out how and turn that off while you work on the fly:

```bash
systemctl list-units --type=service --state=running | grep -vi -E "systemd|dbus|ssh|network|bluetooth|avahi|cron|getty|user@|polkit|udisks|wpa|ModemManager|rtkit|colord|cups"
crontab -l                                  # look for @reboot lines
ls ~/.config/autostart 2>/dev/null
```

If you find the old project there, stop it with `sudo systemctl disable --now <name>.service`. You can turn it back on later with `enable --now`.

Also check whether the old project already uses **I2C address 0x40**. `i2cdetect -y 1` (section 3) lists every address in use.

**Give the Pi an easy name** so the laptop can find it: `sudo raspi-config` → System Options → Hostname → `fly`. The Pi is then reachable as `fly.local`. Mac laptops support `.local` names out of the box. On MIT's network, `.local` names sometimes don't work between devices. If that happens, use the Pi's IP address from `hostname -I`, and make sure the laptop and the Pi are on the **same** Wi-Fi network.

---

## 2. Wiring

> **Do all wiring with the Pi turned off and the servo power supply unplugged.**

### Parts in this diagram
- Raspberry Pi 5 and its official 27 W (5 V 5 A) USB-C supply
- PCA9685 16-channel servo board (the common Adafruit-style blue board)
- 2 × MG90S (base servos A and B) and 1 × SG90/sub-micro (tip)
- A **separate 5 V supply, 3 A or more**, for the servos (a 5 V 4 A barrel brick with a screw-terminal adapter works well)
- A **470–1000 µF electrolytic capacitor**, rated 10 V or higher
- 4 female-to-female jumper wires
- USB mic, plugged into any USB port on the Pi

### Pi → PCA9685 (logic and I2C)

The Pi's 40-pin header, seen from above with the USB ports pointing down and toward you. Pin 1 is the corner pin nearest the SD card, and it has a square pad.

| PCA9685 pin | Connect to Pi pin | Pi pin name |
|---|---|---|
| **VCC** | **pin 1** | 3.3 V (logic power for the chip, *not* for the servos) |
| **SDA** | **pin 3** | GPIO 2 / SDA |
| **SCL** | **pin 5** | GPIO 3 / SCL |
| **GND** | **pin 6** (or 9, 14, 20, 25) | Ground |
| OE | leave unconnected | |
| V+ (on the 6-pin header) | **leave unconnected** | never connect the Pi's 5 V here |

```
 Pi header (top-left corner)          PCA9685 left header
   pin 1  (3V3) ●───────────────────── VCC
   pin 3  (SDA) ●───────────────────── SDA
   pin 5  (SCL) ●───────────────────── SCL
   pin 6  (GND) ●───────────────────── GND
```

### Servo power (the green screw terminal on the PCA9685)

| Screw terminal | Connect to |
|---|---|
| **V+** | **+5 V** from the separate servo supply |
| **GND** (−) | **ground** from the separate servo supply |

- **Common ground:** the servo supply's ground and the Pi's ground must be connected. On the Adafruit-style board, the screw-terminal GND and the logic GND pin are already joined on the board, so the GND jumper from Pi pin 6 takes care of it. If your board is a different clone, check with a multimeter (continuity between the terminal's − and the GND pin).
- **Capacitor:** put it across the servo power: the **long leg / + side to V+**, and the **short leg (the side with the stripe) to GND**. Many PCA9685 boards have a spot for it labeled `C2` next to the terminal. Otherwise, clamp both legs into the screw terminal along with the wires. **Getting the polarity wrong can make it pop.**
- **Never** power the servos from the Pi's 5 V pins. Stalled servos pull current spikes big enough to reboot the Pi.

### Servos → PCA9685 output headers

Each servo's 3-wire plug goes onto one column of 3 pins. Line up the colors: **brown/black = GND** (outer edge of the board), **red = V+** (middle), **orange/yellow = PWM** (signal, toward the chip).

| Channel | Servo |
|---|---|
| **0** | Servo A: **left** base MG90S (at x = −2 cm) |
| **1** | Servo B: **right** base MG90S (at x = +2 cm) |
| **2** | Tip servo (rides on the left link) |

"Left" and "right" are as seen **from the front of the panel**, the side people look at. The rest of the code uses the same view: +x is right and +y is up, away from the servos.

### Attach the horns (do this before tightening the arm screws)

1. Power everything up, install the software (section 3), and run `python tools/calibrate.py` → press **c**. All three servos go to their middle position (90°) and hold there.
2. With the servos held at 90°, push **both arms on pointing straight up**, parallel to each other, toward the fly's area. Straight is easy to judge by eye: hold a ruler or square against them.
3. That's the default in `config.yaml` (`offset_deg: 0`): command 90 = straight up, 0 = pointing right, 180 = pointing left, seen from the front. At home the arms then sit at about 136° (A, up-left) and 44° (B, up-right).
4. The fly loses tiny slivers at the two bottom corners of its area, where an arm would need to point slightly past horizontal. The motion code skips those spots on its own.
5. If the spline teeth don't let an arm sit exactly straight, get it within one tooth and run calibration (section 4) to correct the rest.

### Alternative: servos straight on the Pi (no servo board)

**The default is the PCA9685 board** (`servos.driver: pca9685` in `config.yaml`), wired as above. Power its V+ terminal from a **separate 5 V source**, such as a second port on the power bank. Never use the Pi's 5 V pins: servo current spikes can reboot the Pi and make the speaker buzz.

If you'd rather skip the board, all three servos can run straight from the Pi 5's spare hardware-PWM pins. These make steady signals, so there's no jitter. Set `servos.driver: pi_pwm` in `config.yaml` and wire them like this:

| Wire | Goes to |
|---|---|
| Servo A **orange** (signal) | Pi **pin 32** (GPIO 12), optionally through a 1 kΩ resistor |
| Servo B **orange** (signal) | Pi **pin 33** (GPIO 13), optionally through a 1 kΩ resistor |
| Tip servo **orange** (signal) | Pi **pin 8** (GPIO 14), optionally through a 1 kΩ resistor. The code switches this pin to PWM by itself. |
| All servos **red** | **+** of the separate servo supply (5–6 V: a 5 V 2 A+ supply, or 4 × AA) |
| All servos **brown** | **−** of the servo supply |
| Servo supply **−** | Pi **pin 34** (GND). This shared ground is required. |
| Capacitor 470–1000 µF | across the supply's + and − (long leg / + to +) |

- **The red wires never touch the Pi.** Only the orange signal wires and one ground wire go to the Pi. Wiring a red (5 V) wire to pin 8, 32 or 33 can damage the Pi. The 1 kΩ resistors are cheap insurance against that.
- A breadboard makes this easy: one rail for servo +, one rail for −, with the supply, all three servos and the Pi's pin 34 ground all meeting there.

**Turn the two PWM pins on** (on the Pi, once, then it reboots):

```bash
echo "dtoverlay=pwm-2chan,pin=12,func=4,pin2=13,func2=4" | sudo tee -a /boot/firmware/config.txt && sudo reboot
```

After the reboot, `pinctrl get 12,13` should show `PWM0_CHAN0` and `PWM0_CHAN1`. Pin 8 doesn't need a boot setting: `pinctrl get 14` shows `PWM0_CHAN2` once any servo tool has run. Calibrate as in section 4, including the tip step.

### Speaker: MAX98357A I2S amplifier → Pi

The fly's voice plays from a small speaker driven by a MAX98357A amp board. It uses different pins from the servo board, so the two don't conflict.

| MAX98357A pin | Connect to Pi pin | Pi pin name |
|---|---|---|
| **Vin** | **pin 2** (or 4) | 5 V |
| **GND** | **pin 39** (or any GND) | Ground |
| **BCLK** | **pin 12** | GPIO 18 (I2S bit clock) |
| **LRC** | **pin 35** | GPIO 19 (I2S left/right clock) |
| **DIN** | **pin 40** | GPIO 21 (I2S data) |
| GAIN | leave unconnected | 9 dB (louder: GAIN → GND = 12 dB, quieter: GAIN → Vin = 6 dB) |
| SD | leave unconnected | the amp stays on and plays both channels mixed |

- **Speaker:** a **4–8 Ω, 2–3 W** speaker goes on the amp's **+** and **−** screw terminals. Don't connect either speaker wire to ground. The amp's outputs are not ground-referenced.
- Pins 35 and 40 are at the far end of the header, away from pin 1. Pin 40 is the last pin on the outer row.
- Power the amp from the **Pi's 5 V**, not from the servo supply. The servos make electrical noise that you'd hear as buzzing.
- Keep the mic away from the speaker. The fly ignores the mic while it talks, but less echo is better.

**Turn the amp on in software** (on the Pi, once, then it reboots):

```bash
echo "dtoverlay=max98357a" | sudo tee -a /boot/firmware/config.txt && sudo reboot
```

After the reboot, `aplay -l` should list a card called **MAX98357A**. Test it with:

```bash
cd ~/fly && source .venv/bin/activate && python tools/speaker_test.py
```

Too loud or too quiet? Change `audio.speaker_volume` in `config.yaml` (0–1), or the GAIN pin.

---

## 3. Install the software on the Pi

### Turn on I2C and check the servo board

```bash
sudo raspi-config        # Interface Options → I2C → Yes, then reboot
sudo apt update
sudo apt install -y python3-venv python3-dev i2c-tools libportaudio2 git
i2cdetect -y 1           # you should see "40" in the grid. That's the PCA9685.
```

No `40` in the grid? Check the four jumper wires and that the board's power LED is on.

### Copy the project to the Pi

From the **laptop** (in the folder that contains `Fly on the wall`):

```bash
rsync -av --exclude .venv --exclude __pycache__ "Fly on the wall/" pi@fly.local:~/fly/
```

Use your Pi's username in place of `pi`. Or clone it with git once it's in a repo.

### Make the virtual environment and install packages (on the Pi)

```bash
cd ~/fly
python3 -m venv .venv
source .venv/bin/activate          # do this every time you open a new terminal
pip install --upgrade pip
pip install -r requirements.txt    # takes a few minutes
```

### Download the voice (on the Pi)

```bash
cd ~/fly/voices
wget https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/low/en_US-amy-low.onnx
wget https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/low/en_US-amy-low.onnx.json
cd ..
```

Want a different voice? Browse https://huggingface.co/rhasspy/piper-voices, download both the `.onnx` and the `.onnx.json`, and change `tts.voice_path` in `config.yaml`.

### Add your API key (on the Pi)

```bash
cp .env.example .env
nano .env                          # paste your real key after ANTHROPIC_API_KEY=
```

`.env` is git-ignored, so it never gets committed.

### Check the mic

```bash
python -c "import sounddevice as sd; print(sd.query_devices())"
```

Find your USB mic in the list. If it isn't the default, set `audio.mic_device` in `config.yaml` to part of its name (for example `"USB"`) or its number.

### Run the tests

```bash
python -m pytest tests
```

---

## 4. Milestone 1: motion only

### Calibrate

The simplest version: seat both arms straight up while the servos hold 90° (see section 2, "Attach the horns"), and that's it. The defaults expect exactly that. To fine-tune:

```bash
python tools/calibrate.py
```

1. **Servo A and servo B:** first **take the links (L2) off the elbows** so each arm swings freely. Press **a**, then line the arm up with the reference directions it asks for (straight up, then straight left) using ←/→ (1° steps) and `[` `]` (10° steps). Press Enter at each one. Do the same for **b** (straight up, then straight right). The results are saved into `config.yaml`.
2. **Reconnect the links.** Press **h**: the tip should sit centered, 9 cm above the midpoint between the servos.
3. **Tip:** press **t**. The tool moves the tip to home. Turn the fly until its head points straight up the panel, press Enter, then turn it until it points straight left, and press Enter. (The tip servo always uses this tool.)

### Optional: more precise calibration with a printed target sheet

No need to set the arms at exact angles. You put the fly on five printed marks, and the tool works out each servo's real zero point, direction and gain.

1. **Print a target sheet** at 100% / "actual size" (no "fit to page"). The sheets are in `tools/templates/`:
   - `calibration_targets_back.svg`: if you're working **from behind the panel**, where the shafts and tip pin are visible. This one is mirror-imaged. It's usually the easier choice.
   - `calibration_targets_front.svg`: if you can see the shafts from the front.

   Check that the scale bar measures exactly 5 cm. (To remake the sheets after changing the geometry: `python tools/calibrate_points.py --template`.)
2. **Tape the sheet** so its two "shaft" crosshairs sit right over the two servo shafts (look straight down at each one).
3. **Run it**, with the links on and servo power on:

   ```bash
   python tools/calibrate_points.py --from-behind     # leave off --from-behind if you're using the front sheet
   ```

   For each mark, P1 to P5, the fly glides roughly there. Nudge it with the **arrow keys** until the tip pin is dead on the mark (**space** switches between 1 mm and 0.2 mm steps), then press **Enter**. **s** skips a mark.
4. It prints the fit and how many mm off each mark is. Under 1–2 mm is good. Type **y** to save to `config.yaml`, then let it visit every mark so you can see it land.

If a mark is way off, the sheet probably slipped or wasn't printed at 100%. Just run it again.

To try the motion code on a laptop with no hardware, add `--no-servos` to any of these commands.

### Try the motions

```bash
python tools/motion_test.py tour --scale 0.3   # small, gentle tour first
python tools/motion_test.py tour     # visits the 4 corners + center, prints angles
python tools/motion_test.py idle     # should look like a bored fly
python tools/motion_test.py think
python tools/motion_test.py talk     # fake speech: jitter, dart after each "sentence"
python tools/motion_test.py dart
```

**Done when** this runs for 10 minutes with no stutters, stalls, or Pi reboots:

```bash
python tools/motion_test.py idle --minutes 10
```

If the Pi reboots or the servos twitch randomly, the servo supply is too weak or the grounds aren't shared (see section 7).

---

## 5. Milestone 2: text conversation

```bash
python main.py --text --no-servos
```

The fly opens with "What you up to? What are you doing?" Type a reply and press Enter. Each sentence of its answer prints on its own `FLY:` line. Drop `--no-servos` to have the mechanism move as well. Quit with Ctrl+C.

---

## 6. Milestones 3 and 4: voice loop and choreography

With the USB mic and the MAX98357A speaker both on the Pi, everything runs on the Pi. Start it over SSH:

```bash
cd ~/fly && source .venv/bin/activate
python main.py                       # full demo. Add --no-servos to test without the mechanism
```

Startup takes about 40 s: Whisper loads its model, and the fallback lines are generated into `assets/` the first time.

**Talking to it:** wait for `[listening]`, then speak. Every turn prints a timing line:

```
[timing] end of speech → transcript +0.62s → first sentence +1.35s → first audio +1.71s
```

The goal is first audio in under about 3 s.

Other modes:

```bash
python main.py --push-to-talk        # press Enter to start/stop talking (noisy rooms)
python main.py --speaker remote      # play the voice on a laptop instead (see below)
```

**Echo:** the mic can hear the speaker. The fly ignores the mic while it talks (plus 150 ms). If it still hears itself, raise `audio.tail_ms_local` or move the mic further from the speaker.

### Optional: use a laptop as the speaker

The older setup, which plays the voice on a laptop over Wi-Fi, still works. Run `python main.py --speaker remote` on the Pi. Then on the laptop (once):

```bash
cd "Fly on the wall"
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-laptop.txt
```

and each time:

```bash
python laptop_audio.py --pi fly.local          # or the Pi's IP address
```

Bluetooth headphones add about 1 s of delay. The bridge accounts for it.

---

## 6b. The camera (the fly can see you)

The Pi camera (OV5647, on the ribbon connector) lets the fly remark on what it sees: "Ooh, Harvard shirt! Slumming it at MIT today?"

**How it works:** the moment you start talking, the Pi snaps one small photo (640 × 480, about 0.8 s, done while you're still talking, so it adds no wait). The photo goes to Claude along with what you said. The fly may mention something you're wearing or carrying, mostly early in the conversation. It's told never to comment on anyone's body, face, age or anything personal. Only the newest photo is sent; older ones are dropped from the conversation.

**Plugging in the camera:** always **shut the Pi down first** (`sudo shutdown now`, unplug the power). The Pi 5 needs the narrow-ended Pi 5 camera cable. The Pi only looks for a camera when it starts up. Check it's seen with:

```bash
rpicam-hello --list-cameras
```

**Aim and test it:**

```bash
python tools/camera_check.py --photo-only        # takes camera_check.jpg so you can check the framing
python tools/camera_check.py "Hi!"               # photo + what the fly would say about it
python tools/camera_check.py "Hi!" --speak       # ...and says it out loud
```

To look at the photo on your laptop: `scp risdq@fly.local:~/fly/camera_check.jpg .`

Point the camera where a rider's chest and shoulders will be, about 1–1.5 m away. If the picture comes out upside down, set `camera: rotation: 180` in `config.yaml`.

**Turning it off:** `python main.py --no-camera`, or `camera: enabled: false` in `config.yaml`.

**Privacy:** photos are taken in memory and deleted right after they're sent to Claude (the Anthropic API). Nothing is saved on the Pi unless you turn on `save_last_photo`. Riders don't know the fly can see them, so put up a small sign (for example "This fly has a camera and talks to an AI") when it's in a real elevator.

## 7. Tuning and troubleshooting

Every number is in **`config.yaml`**: motion speeds and sizes, VAD silence time, Whisper model, voice pitch, and more.

| Problem | Try |
|---|---|
| Pi reboots or servos jump when moving | Servo supply too small, missing capacitor, or grounds not shared. Never power servos from the Pi. |
| Servos buzz while the fly is listening | Set `servos.relax_while_listening: true` |
| `[motion] skipped unsafe target` | That spot needs a servo angle outside `min_deg`/`max_deg`. Re-check the horns (section 2) and calibration. |
| The fly hears itself | Raise `audio.tail_ms_local`, or move the mic away from the speaker |
| No sound from the speaker | `aplay -l` should list MAX98357A. Check the overlay line in `/boot/firmware/config.txt`, the BCLK/LRC/DIN pins, and `speaker_volume`. |
| Clicks or pops | Normal for a moment at startup. If it pops on every sentence, check the amp's GND wire. |
| It cuts you off mid-sentence | Raise `vad.end_silence_ms` (for example 1000) |
| It reacts to background noise | Raise `vad.aggressiveness` to 3, or use `--push-to-talk` |
| Replies too slow | `stt.model: tiny.en`. Check the `[timing]` lines to see which step is slow. |
| Voice too squeaky / too deep | `tts.pitch_up` (1.0 = natural) |
| Laptop can't find `fly.local` | Use the Pi's IP (`hostname -I` on the Pi). Same Wi-Fi network? |
| `No input device matching` | Run the `sd.query_devices()` check in section 3 and set `audio.mic_device` |

**Model settings:** `llm.model` is `claude-haiku-5-5`, with thinking turned off and effort set to `low` for the fastest replies. If the replies feel too shallow, try `thinking: adaptive`, which is slower.

---

## Project map

```
main.py             the loop: wake → greet → listen → think → talk → …
persona.py          the fly's personality and opening line (edit freely)
config.yaml         every tunable number
llm.py stt.py tts.py vad.py   brain, ears, voice, end-of-speech detection
audio/              mic + speakers (local = MAX98357A on the Pi, remote = laptop)
laptop_audio.py     runs on the laptop: the speaker bridge
motion/             kinematics.py (math) · servos.py (PCA9685) · choreo.py (behaviors)
tools/              camera_check.py · calibrate_points.py · calibrate.py · servo_check.py · motion_test.py · speaker_test.py · voice_samples.py
camera.py           the fly's eye: one photo per turn, sent to Claude
presence.py         person-detection hook (not built yet)
```
