# Fly on the Wall

A small talking fly that lives on an elevator wall at the MIT Media Lab. A 3D-printed fly sits on a thin panel. A hidden five-bar linkage moves it with magnets, so it darts and twitches like a real fly while it chats with riders through a voice AI.

`CLAUDE.md` is the build spec for the first demo: voice conversation plus fly movement. Open this folder in Claude Code and ask it to build milestone 1.

## Current hardware plan

| Part | Choice | Notes |
|---|---|---|
| Computer | Raspberry Pi 5 | Runs speech-to-text (Whisper), the voice (Piper), the Claude API call and the servos |
| Servo driver | PCA9685, 16-channel, I2C | `pigpio` doesn't work on the Pi 5 |
| Base servos | 2× MG90S | Metal gears survive constant twitching |
| Tip servo | 1× sub-micro, 2–4 g | Rotates the fly. Keep the tip light. |
| Linkage | Servos 4 cm apart, 6 cm driven arms, 8 cm links | All lengths are pivot center to pivot center. Usable area is about 7 × 7.5 cm, centered about 9 cm above the servo shafts. |
| Fly attachment | Two magnets in the fly (head and tail, opposite poles) and a matching pair on the carrier | Locks the fly's rotation and gives the Hall sensor a clean signal later |
| Mic | USB mic on the Pi | |
| Speaker (v0) | Laptop speakers over Wi-Fi (`laptop_audio.py`) | Later: a speaker on the Pi, or a USB speakerphone |
| Pi battery | Leaning toward the Geekworm X1202 (4× 18650, 5.1 V 5 A) | Alternative: PiSugar 3 Plus (5000 mAh, but only 3 A, about 3–4 h) |
| Servo power | Separate 5 V rail with a 470–1000 µF capacitor, grounds tied to the Pi | Never power the servos from the Pi's 5 V pin |

## Later features (not in v0)

- **Camera:** greet people when they walk into the elevator.
- **Hall sensor on the carrier:** lift the fly and it listens, put it back and it answers.
- **LED in the fly:** inductive power, or a coin cell with a reed switch.
- **Floating look:** clear standoff legs so the fly hovers 5–8 mm off the panel. True magnetic levitation doesn't work on a vertical wall.

## Open questions

- Wi-Fi in the elevator: test it with a continuous ping while riding.
- Building facilities: get permission before mounting anything with a lithium battery in an elevator.
