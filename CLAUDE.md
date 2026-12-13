# Fly on the Wall — v0 demo (voice + fly motion)

A talking fly character that lives on an elevator wall at the MIT Media Lab. A 3D-printed fly sits on the front of a thin panel. Behind the panel, a five-bar linkage (two servos) moves a magnet carrier, and a third small servo at the tip rotates the fly. The fly listens, answers in a cheeky little voice, and moves like an animated fly while it talks.

**This version tests one thing:** a voice conversation where the fly's movement is choreographed to its speech. The camera, the Hall-sensor pickup and the LED come later. Leave clean hooks for them, but don't build them.

The person building this is a designer and hardware person, not a software engineer. Keep the code simple, readable and well commented, and explain setup steps plainly.

---

## The interaction

1. On start, the fly does a short "wake up" twitch, then says its opening line: **"What you up to? What are you doing?"**
2. It **listens**. It stays still so servo noise doesn't get into the mic, and it records until the person stops talking.
3. It **thinks** with small twitches and quick little turns while the reply is being generated.
4. It **talks**, one sentence at a time:
   - During a sentence: small, fast jitters at the current spot, roughly following how loud the speech is.
   - At the end of each sentence: it **darts** to a new spot 1–3 cm away and snaps to a new heading, pauses a moment, then says the next sentence from there.
5. Back to listening. Loop forever. Ctrl+C returns the fly to its home position and exits cleanly.

When it's waiting with nobody talking, it idles: it rests most of the time, with an occasional twitch, a short "grooming" wiggle, or a small hop.

The goal is for it to feel like a cartoon fly that can't sit still, and that moves *between* thoughts.

---

## Hardware (v0)

| Part | Notes |
|---|---|
| Raspberry Pi 5 | Raspberry Pi OS (64-bit, Bookworm or newer). Use the official 5 V 5 A supply while developing. |
| PCA9685 16-channel servo driver (I2C) | Drives all servos. Channels: 0 = servo A (left base), 1 = servo B (right base), 2 = tip servo. |
| 2 × MG90S | Base servos of the five-bar linkage |
| 1 × sub-micro servo (2–4 g) | Tip rotation (an SG90 is OK for the first prototype) |
| Separate 5 V supply for servos (≥ 3 A) | Goes to the PCA9685's V+ terminal. **Connect its ground to the Pi's ground.** Put a 470–1000 µF capacitor across the servo rail. Never power the servos from the Pi's 5 V pin. |
| Mic | **Plugged into the Pi** (USB). The code picks the device by name or index from `config.yaml`. |
| Speaker | **MAX98357A I2S amp + small speaker on the Pi** (`speaker: local`, `dtoverlay=max98357a`). Pins: BCLK GPIO18, LRC GPIO19, DIN GPIO21, Vin 5 V. The laptop speaker bridge (`speaker: remote`) still works as an option. |
| Laptop | Runs only `laptop_audio.py`, a speaker bridge. Must be on the same network as the Pi. |
| Camera | **Removed.** Conversations start when the mic hears a voice (see `wake:` in `config.yaml`). |

**Important for the Pi 5:** the `pigpio` library does **not** work on the Pi 5. Use the PCA9685 through `adafruit-circuitpython-servokit` (or `adafruit-circuitpython-pca9685`). Enable I2C with `sudo raspi-config` → Interface Options → I2C.

---

## Software stack

Everything runs on the Pi. The language model is a cloud API call. Speech-to-text and text-to-speech run locally on the Pi, which keeps latency low and lets the code know exactly when each sentence starts and ends.

| Job | Default | Notes |
|---|---|---|
| Language model | Anthropic API, model `claude-haiku-5-5`, streaming | Key in `ANTHROPIC_API_KEY` (load from a `.env` file that is **git-ignored**). Model name lives in config. |
| Speech-to-text | `faster-whisper`, model `base.en`, int8 | Runs fine on a Pi 5. Make the model size configurable. |
| End of speech | `webrtcvad` (or Silero VAD) | Stop recording after ~0.8 s of silence; cap each turn at 15 s. |
| Text-to-speech | Piper (`piper-tts`), a small English voice | Generate **one sentence at a time** so motion can sync to sentence boundaries. Optional: slight pitch-up for a "fly" voice. |
| Audio input/output | `sounddevice` + `numpy`. Mic and speaker are **configured separately**: `mic: local` (v0) and `speaker: remote` (v0: the laptop over a WebSocket, using `websockets`) or `speaker: local` (later) | Half duplex: **never record while the fly is speaking.** |
| Servos | `adafruit-circuitpython-servokit` | |
| Config | `config.yaml` | Every tunable number lives here, not in code. |

Use Python 3.11+, a virtual environment (`python -m venv .venv`), and a `requirements.txt`. Keep dependencies minimal.

---

## Project layout

```
fly/
  CLAUDE.md
  README.md            # plain-language setup and run instructions
  requirements.txt
  config.yaml
  .env.example         # ANTHROPIC_API_KEY=...
  .gitignore           # .env, .venv, model files, __pycache__
  main.py              # runs the loop: idle → greet → listen → think → talk → listen ...
  persona.py           # system prompt + opening line
  audio/
    base.py            # Mic interface: chunks(); Speaker interface: play(audio) → started/finished events
    mic_local.py       # mic plugged into the Pi (v0)
    speaker_local.py   # speaker plugged into the Pi (later)
    speaker_remote.py  # Pi-side WebSocket server that sends audio to laptop_audio.py (v0)
  laptop_audio.py      # runs on the LAPTOP: plays the Pi's audio and reports playback events
  vad.py               # voice activity detection: records one utterance from mic chunks
  stt.py               # faster-whisper wrapper
  llm.py               # streaming Claude call; yields complete sentences
  tts.py               # Piper wrapper: sentence → audio array
  motion/
    kinematics.py      # five-bar forward/inverse kinematics, workspace checks
    servos.py          # PCA9685 output, per-servo calibration, mock mode
    choreo.py          # motion behaviors: idle, listen, think, talk, sentence_end, home
  tools/
    calibrate.py       # interactive servo calibration
    motion_test.py     # runs the motion behaviors with no audio, for tuning
  tests/
    test_kinematics.py
```

---

## Modes (so it can be developed and tested in pieces)

- `python main.py`: the full demo.
- `python main.py --no-servos`: mock servos that print the target positions. Lets you work on a laptop or with the mechanism unplugged.
- `python main.py --text`: type instead of talking, and print replies instead of speaking. Motion still runs, unless `--no-servos` is also given.
- `python main.py --push-to-talk`: press Enter to start and stop recording, instead of using VAD. Useful in noisy rooms.
- `python main.py --speaker remote` (the v0 default) or `--speaker local`: where the fly's voice plays. This can also be set in `config.yaml`. The mic is always on the Pi.
- `python tools/motion_test.py [idle|think|talk|dart|tour]`: motion behaviors only.

---

## Speaker through the laptop (v0)

There's no speaker on the Pi yet. **All the code runs on the Pi, and the mic is plugged into the Pi.** The laptop acts only as a remote speaker.

```
Raspberry Pi 5 (main.py)                         Laptop (laptop_audio.py)
  USB mic → VAD → STT → Claude → TTS
  sentence audio + id ───────────── WebSocket ──▶  speakers
  choreography + servos ◀── playback events ────   (started / finished)
```

- **Connection:** the Pi runs a WebSocket server (default port 8765, set in `config.yaml`). The laptop connects with `python laptop_audio.py --pi <pi-hostname-or-ip>`, for example `fly.local`. It reconnects automatically if Wi-Fi blips. Print a clear "connected / waiting for laptop" status on both sides. If no laptop is connected, the Pi prints each reply instead of speaking it, and still runs the motion with estimated timing, so the demo never stalls.
- **Speaker:** the Pi sends each sentence as one message: an id, the sample rate (Piper's native rate) and the int16 samples. The laptop queues the sentences and plays them in order. Base64 inside JSON is fine at this size. Binary frames are fine too.
- **Syncing motion:** the laptop sends `{"event": "started", "id": ...}` when it actually starts playing a sentence, and `{"event": "finished", "id": ...}` when it ends. The Pi computes the loudness envelope from the audio it sent and starts that envelope when the `started` event arrives, so the jitter lines up with what people hear. The sentence-end dart is triggered by `finished`.
- **Half duplex:** the Pi's mic stays on, but the Pi **throws away mic audio from the moment it sends a sentence until 300 ms after the last `finished` event** (the tail length is configurable). The extra margin covers network delay. Echo risk: the laptop speakers can be heard by the Pi's mic. Keep them apart, or use headphones on the laptop while testing.
- **Laptop script requirements:** one file, and only `sounddevice`, `numpy` and `websockets`. It must work on macOS. It takes `--list-devices` and `--output` to pick the playback device.
- **The local speaker** (`speaker_local.py`) implements the same Speaker interface, with a device on the Pi, and gives the same started/finished events. Nothing outside `audio/` should know which speaker is in use.

---

## The mechanism: geometry and math

Coordinates are in **centimeters**, in the plane of the panel. The origin is the midpoint between the two base servo shafts. +x points right and +y points up the panel (away from the servos).

All lengths are **pivot center to pivot center**:

- Servo spacing `d = 4.0`: servo A shaft at (−2, 0), servo B shaft at (+2, 0)
- Driven arms `L1 = 6.0` (servo shaft → elbow)
- Links `L2 = 8.0` (elbow → shared tip pin)

These go in `config.yaml` so they can be changed if the printed parts differ.

**Forward kinematics** (servo angles → tip). Arm angles θA and θB are measured from +x, counterclockwise.
- Elbow C = A + L1·(cos θA, sin θA), elbow D = B + L1·(cos θB, sin θB)
- Tip P = the intersection of the circle of radius L2 around C and the circle of radius L2 around D, taking **the solution with the larger y** (away from the base).

**Inverse kinematics** (tip → servo angles). For each base servo S with target P:
- r = |P − S|. This requires L2 − L1 < r < L1 + L2.
- φ = atan2(Py − Sy, Px − Sx)
- α = acos((L1² + r² − L2²) / (2·L1·r))
- **Servo A (left): θA = φ + α**, so its elbow points outward to the left. **Servo B (right): θB = φ − α**, so its elbow points outward to the right.

**Safety checks.** Reject or clamp any target that:
- is outside the safe rectangle, by default x ∈ [−3, 3] and y ∈ [6, 12] (the linkage's usable area is about 7 × 7.5 cm centered near y = 9);
- needs a servo angle outside its calibrated limits;
- puts the angle between the two links at the tip outside 30°–150°. Outside that range the linkage is close to straightening out or folding, and the motion becomes jerky.

**Tip rotation.** The tip servo is mounted on the **left link (C → P)**, so it rotates along with that link. The fly's heading is in the panel's frame: 0° means the fly faces +y (up), counterclockwise is positive. The default allowed range is −90° to +90°.
- link_heading = the direction of C → P, in the same convention
- tip_servo_angle = tip_center + (desired_heading − link_heading)
- Clamp the result to the tip servo's limits. If it's out of range, use the nearest heading that's in range.

`tests/test_kinematics.py` must check that inverse kinematics followed by forward kinematics returns the same point (within 0.01 cm) for a grid of points across the safe rectangle, and that unsafe points are rejected.

**Calibration.** Servo pulse angles don't match the geometric angles. In `config.yaml`, give each servo:
- `channel`
- `offset_deg` and `direction` (±1), mapping geometric angle → servo command
- `min_deg` and `max_deg`
- a pulse-width range (MG90S default 500–2500 µs)

`tools/calibrate.py` steps through one servo at a time with the keyboard (arrow keys or +/−, in 1° steps), asks the user to line the arm up with marked reference angles (for example "point the arm straight right" for 0°, "straight up" for 90°), and writes the offset and direction into `config.yaml`. It also has a "go home" command. **Home** is the tip at (0, 9) with heading 0°.

---

## Motion behaviors (`motion/choreo.py`)

Motion runs in its own thread or asyncio task and takes commands (`idle`, `listen`, `think`, `talk_start`, `loudness(rms)`, `sentence_end`, `home`) from a queue, so audio never blocks motion. The motion loop updates at about 50 Hz.

All of these numbers live in `config.yaml`. Use the defaults below.

- **Dart:** pick a new target 1–3 cm from the current spot, inside the safe rectangle. Move there in about 100–150 ms, which is effectively a snap. The heading usually points along the direction of travel, with some randomness. Settle for 150–400 ms afterward.
- **Twitch:** 2–4 quick moves of ±1–3 mm and ±5° heading, about 40 ms each, ending back near the start point.
- **Groom:** about 1 s of fast, tiny heading wiggles (±8°) with no position change.
- **Idle:** rest for a random 1–5 s, then do one of: a twitch (50%), a groom (20%), a dart (20%), or a turn in place (10%). Bias darts back toward the middle so the fly doesn't get stuck in a corner.
- **Listen:** **completely still**, facing roughly toward the center (heading near 0°), so servo noise stays out of the mic. One small "perk up" twitch right when listening starts is fine.
- **Think:** while waiting for the first sentence of the reply, do a small twitch every 300–600 ms and the occasional quick ±30° look-around.
- **Talk (during a sentence):** stay at the current spot. While the speech loudness is above a threshold, add micro-jitter (±0.5–1.5 mm, ±4° heading) about every 120–200 ms, scaled by loudness. When the audio goes quiet (between words), hold still.
- **Sentence end:** a dart plus a heading snap, then a short beat (200–500 ms) before the next sentence starts playing. This is the key behavior: **the fly moves between thoughts.**
- **Home:** move smoothly (no darting) to (0, 9) at heading 0°. Used on startup and shutdown.

Keep the servos out of their jerky regions (see the safety checks), and never command all three servos to make big moves at exactly the same instant. Stagger the start of the tip servo by about 20 ms to soften current spikes.

---

## Conversation pipeline

```
listen (VAD) → speech-to-text → Claude (streaming) → split into sentences → Piper TTS per sentence → playback queue
                                                                                  ↘ choreography: talk / sentence_end
```

- Stream the model's response, and split sentences on `.`, `!` and `?`, taking care with abbreviations and numbers. Send each complete sentence to TTS right away.
- While sentence N is playing, generate audio for sentence N+1 so there's no gap other than the planned sentence-end beat.
- For each sentence: send `talk_start`, play it (streaming loudness to choreo), send `sentence_end`, wait for the dart to settle, then play the next.
- Keep the conversation history (last ~10 turns) in memory only. Reset it if nobody has talked for a while (`listen.reset_history_after_s`), then idle until the next voice, which starts a new conversation with a "Hey, hey you!"
- **Turn on mic recording only after playback has finished and the speaker has gone quiet** (add a ~150 ms tail).
- Log timing for each turn (end of speech → transcript → first sentence from the model → first audio playing) to the console. Speeding this up is the main thing to tune.

**Errors.** If the API call fails or Wi-Fi drops, the fly says a pre-generated line, such as "Bzzt. Lost my signal. Ask me again in a sec?", and goes back to listening. Pre-generate these fallback lines with Piper at startup and cache them in `assets/`. If nothing intelligible was heard (an empty transcript or under ~2 words of noise), don't call the model. Just go back to listening, maybe with a small confused head tilt.

---

## Persona (`persona.py`)

Opening line, always spoken first: **"What you up to? What are you doing?"**

The system prompt, in spirit:

> You are a small, nosy, friendly fly who lives on the wall of an elevator at the MIT Media Lab. You're curious about everyone who rides with you: what they're working on, where they're headed, what they had for lunch. You talk in short, punchy, casual sentences, usually 1–3 per reply, and never more than about 40 words in total. Elevator rides are short. Each sentence should be a complete little thought, because you move to a new spot after every sentence. You're playful and a bit cheeky, sometimes make fly jokes (buzzing, walls, ceilings, being "a fly on the wall"), but you're kind, and you never make fun of people. You often end with a question to keep the conversation going. You don't use emoji, lists, or stage directions, because everything you say is spoken aloud. If someone asks where a room, lab group or person is in the building, say you're still learning the building's map, and suggest the directory in the lobby. Never invent room numbers or locations.

Keep the prompt in `persona.py` so it's easy to edit. Directions come later from a real directory file. Leave a `get_directions()` stub with a TODO.

---

## Milestones (build and check in this order)

1. **Motion only.** `kinematics.py` and its tests pass. `calibrate.py` works. `motion_test.py tour` visits the four corners and center of the safe rectangle without any jerky positions. `motion_test.py idle` looks like a fly.
   - *Done when* the fly can run idle mode for 10 minutes with no stutters, stalls, or Pi reboots.
2. **Text conversation.** `main.py --text --no-servos` holds a conversation, opens with the greeting, and splits replies into sentences correctly.
3. **Voice loop.** `laptop_audio.py` connects to the Pi. Pi mic → transcript → reply → spoken audio on the laptop speakers works end to end, with mic audio ignored while the fly speaks, and timing logs printed.
   - *Done when* the delay from end of speech to first audio is usually under about 3 s.
4. **Choreography.** Talk jitter tracks loudness, and a dart happens at every sentence end. Full `main.py` runs.
   - *Done when* a 5-minute conversation runs without crashes, with motion clearly synced to speech.

After each milestone, update `README.md` with exactly how to run what was just built.

---

## Not in v0 (leave hooks, don't build)

- **Camera:** removed (Dec 2026). The fly now wakes when it hears a voice and calls out a line from `persona.HAIL_LINES`.
- **Hall-sensor pickup:** lifting the fly means "listening", putting it back means "speak". Leave room in the state machine for an external "start/stop listening" event so this can replace VAD later.
- **Fly LED, building directory, offline mode, battery power.**

## Conventions

- Plain Python with type hints and docstrings. Prefer readable code over clever code.
- No secrets in the repo. `.env` is git-ignored, and there's a `.env.example`.
- Every behavior number is in `config.yaml`.
- Ask before adding a heavy dependency or changing the hardware assumptions above.
