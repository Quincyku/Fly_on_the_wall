# Fly integration: A Fly in the Elevator, running on Fly on the Wall

This folder joins the two halves of the project:

- **A Fly in the Elevator** (this repo): the building, the rules of the interaction, the evaluation.
- **Fly on the Wall** (Quincy's repo): the fly that listens, talks and moves on the Raspberry Pi.

Nothing in Fly on the Wall is changed. This folder is copied next to its `main.py`, and a different command starts it. It uses Fly on the Wall's voice, ears and movement, and gives the fly a different thing to do: **one ride at a time**, instead of an open conversation.

Written by Claude for Leticia on 13 December 2026, from the code in Fly on the Wall as pulled that day.

## Run it

**1. Copy the folder.** Put the whole `fly_integration` folder inside the Fly on the Wall project, next to `main.py`:

```
Fly_on_the_wall/
  main.py
  config.yaml
  fly_integration/      <- this folder
```

There is nothing new to install. It uses the packages Fly on the Wall already needs.

**2. Try it on a laptop, typing.** No Pi, no microphone, no servos, no internet:

```bash
cd Fly_on_the_wall
python -m fly_integration.ride --text --no-servos --offline
```

Press Enter when "someone steps in", then type what the rider says (`three`, `shh`, or Enter for silence).

**3. Add the language model.** With the key in Fly on the Wall's `.env`, as usual:

```bash
python -m fly_integration.ride --text --no-servos
```

**4. On the Pi, for real:**

```bash
python -m fly_integration.ride                 # microphone, voice and servos
python -m fly_integration.ride --only music    # always the same intervention, for a demo
python -m fly_integration.ride --only fact
```

Ctrl+C stops it. `python main.py` still runs Fly on the Wall exactly as before.

**5. Check it.** From the Fly on the Wall folder:

```bash
python -m unittest discover -s fly_integration/tests -t .     # 53 checks, about 40 seconds
```

## What one ride does

1. **Something says riders are in.** For now this is a voice, because that is what Fly on the Wall hears. It should be the sound of the doors: see "Not done yet". What was said is thrown away. Nobody has agreed to anything yet.
2. **What the fly does is drawn at random** from six interventions. This is the experiment, so nothing about the riders changes the odds.

   | Drawn | What the fly does |
   |---|---|
   | `nothing` | Stays still and silent. The baseline situation. |
   | `move` | Notices the riders with a quick move. No sound. |
   | `music` | Moves and sounds like elevator music for 6 seconds. |
   | `greeting` | Asks the floor. Then a greeting with no fact. |
   | `fact` | Asks the floor. Then one fact: the weather, a lab event, or the level they are going to. |
   | `funny` | Asks the floor. Then something funny. |

3. **If it speaks, it asks first:** "Which floor are you going to?"
   - A level as an answer is the consent. Only then does it say its line, and only then are the rider's words looked at.
   - No answer, "shh", "not now", or an answer with no level in it: it stays quiet for the rest of the ride.
4. **One line**, 12 words at most. Then it holds still and listens for 5 seconds.
5. **If someone answers, it replies once**, short, and then only listens.
6. **The rest of the ride it listens**: how many times someone speaks, and for how many seconds. This is what tells whether the cabin got more talkative.
7. **One row goes into the ride table**, with the floor beeps it heard on the way.

Rules that hold on every ride:

- **Do not interrupt.** If a voice starts again within a second, the riders are in a conversation. The fly only moves, and the table says it held back.
- **Do not repeat.** It never opens with the same sentence twice on the same day.
- **"Shh" or "not now"** silences it for that ride, and the table says so.

## Where its lines come from

In this order:

1. **Prepared.** While nobody is in the cabin, the fly asks the language model for a few lines with the facts of that moment, and voices them. About ten every half hour. During a ride there is nothing to wait for.
2. **Template.** If there is no prepared line (no network, no key), a plainer one is built from the same facts: `Hello. Level 3 is home to City Science.`
3. **Built in.** A few greetings, and one funny line: the example from the project page.

The prompt is the one from the synthetic trials in the digital twin, with the limit lowered from 18 to 12 words. The only call made during a ride is the one reply. If it takes more than 6 seconds or fails, the fly stays quiet and the table says why.

The templates and the built-in greetings are Claude's wording. Change them in `lines.py`.

## What the fly knows

| | From | During a ride |
|---|---|---|
| What is on each level | `building.json`, a copy of `website/fly-building.json` | In memory |
| Lab events | The public events page, read every 30 minutes | From the copy. Older than 26 hours: not used. |
| Weather | Open-Meteo, read every 15 minutes | From the copy. Older than 2 hours: not used. |
| Foodcam | **Not connected.** See below. | Only if food was put out less than 10 minutes ago |

## The ride table

`fly_integration/state/rides.csv`: one row per ride. It opens in Excel, Numbers or Google Sheets. It is never committed.

`example_rides_made_up.csv` in this folder shows what it looks like after 16 rides. **Those rows are invented**, to show the columns. They are not data.

| Columns | What they say |
|---|---|
| `day`, `weekday`, `clock` | When the ride ended |
| `intervention`, `did`, `held_back` | What was drawn, what the fly really did, and why if they differ |
| `trigger`, `sound_on_enter` | What started the ride; whether the short sound was on |
| `asked_floor`, `answered`, `consent`, `level` | The question, and the level the rider named |
| `asked_quiet` | Someone said "shh" or "not now" |
| `topic`, `line`, `line_from`, `line_done_s` | The fly's own line, where it came from, and when it finished |
| `replied`, `reply_after_s` | A voice within 5 seconds of the line: the main outcome |
| `fly_replied`, `reply_failed` | Whether the fly answered back, and why not |
| `voices_after`, `voice_seconds_after` | How many times someone spoke during the ride, and for how long |
| `beeps`, `beep_times` | Floor beeps heard: how many floors the cabin passed, and when |
| `seconds` | How long the ride lasted for the fly |
| `weather_age_s`, `events_age_s` | How old its facts were |

- `intervention` is what was drawn. `did` is what really happened. Compare by `intervention`, so that the comparison stays random.
- **No audio is stored, and none of the riders' words.** About what they said, the table has only the level, whether they asked for quiet, and how long there were voices. The fly's own line is kept.
- Before consent the fly does not turn speech into text at all. It only notices that there is a voice.

## What the fly hears of the elevator

Two recordings were made on 13 December, one in the cabin and one at the landing. From them:

- **The elevator beeps each time it passes a floor.** The beep is a stack of tones 375 Hz apart, loudest at 2250, 2625 and 3000 Hz, a quarter of a second long. While the cabin moves there is one every 2.3 seconds.
- **`elevator_sounds.py` recognises that beep.** It found every beep in both recordings (2 and 4) and nothing else: not the doors, not the voices, not the other tones.
- The fly listens for it on every ride, also while it is talking, and writes how many it heard. That gives the length of each ride in floors, which nothing else did.
- The beeps can be heard in the cabin while it travels to pick someone up. So the fly could know that riders are about to step in. This is not used yet.

Check a recording of your own (a .wav file): `python fly_integration/elevator_sounds.py recording.wav`

**A warning that comes from the same recordings.** Fly on the Wall decides "someone is talking" with a voice detector. On these recordings that detector marks 65 to 75 percent of the time as speech, including stretches where there are only doors and motor. If the Pi's microphone behaves like the phone that made the recordings:

- the fly will wake up on door noise, not only on voices;
- it will think a conversation is going on and hold back (the "do not interrupt" rule);
- `voices_after` will count the elevator's own noise as talk.

This has to be checked on the Pi, in the cabin, before any ride is counted. A setting to try first is `vad.aggressiveness: 3` in Fly on the Wall's `config.yaml`; on the recordings it helped only a little.

## The numbers

`ride_config.yaml` has every number of the ride: the odds of each intervention, how long it waits, how many words. Fly on the Wall's own `config.yaml` (servos, voice, microphone) is used as it is.

## What has been checked, and what has not

**Checked here**, against the real Fly on the Wall code, in typing mode with pretend servos and no network:

- Every branch of the ride: each intervention, no answer, "shh", an answer with no level, a conversation in progress, the one reply, a reply that fails, running out of lines.
- That the riders' words never reach the table.
- The microphone path, with a pretend microphone: what is turned into text and what is not, and that the microphone is not opened while the fly's own voice is still sounding.
- The events reader, against copies of the real page's structure.
- The floor beep, on the two real recordings (here only: they have people's voices, so they are not in the repo) and on sounds made to match them.

**Not checked. These need the Pi:**

- The real microphone, voice and servos. Nothing here has run on a Raspberry Pi.
- A real call to the language model. The call copies the settings Fly on the Wall uses, but it has not been made.
- How it sounds. The elevator music is eight notes made by the program. It is a placeholder.
- Timing in the real elevator.
- **Whether the voice detector can tell voices from the elevator's own noise.** See the warning above.

## Not done yet

1. **The doors.** The fly cannot hear the doors yet. The ride starts with a voice and "ends" 20 seconds later. So:
   - it never speaks to a rider who is alone and silent;
   - it cannot say goodbye when the doors open (`say_goodbye` is off);
   - it cannot tell a one-floor ride from a long one.

   The doors have no chime of their own, only their noise. One recording is not enough to recognise it safely. It needs about ten openings and closings recorded with the Pi's microphone, some with people talking. The floor beep may give a simpler way: when the beeps stop, the cabin has arrived, and the doors open about 3 seconds later (seen once). The place to plug either in is `MicEars.wait_for_riders` in `ride.py`.
2. **Foodcam.** No public source exists. See section 1 below. The place to plug it in is `sources/foodcam.py`.
3. **Number of riders.** With one microphone the fly cannot count people. The table has voices, not heads.
4. **One decision still open.** For `move` and `music` the fly does not ask the floor, because it does not speak. On the project page the answer to the question is the consent for everything. If the question should come first even for music, it is a small change in `one_ride`.

---

# The four questions settled first

Before joining the code, four things had to be answered.

| | Question | Where it stands |
|---|---|---|
| 1 | Where does the fly read the foodcam from? | **Open.** There is no public source. Someone inside the lab has to say which of three routes exists. |
| 2 | Can the Pi read the lab calendar by itself? | **Solved.** `sources/events.py`. Run it once to confirm. |
| 3 | Does the fly finish talking before the doors open? | **Estimated, not measured.** A 12-word line fits. Three rides with a stopwatch will settle it. |
| 4 | What happens with no Wi-Fi in the elevator? | **Built.** A ride does not need the network, except for the one reply. `tools/net_probe.py` measures the real elevator. |

## 1. Foodcam

**What it is.** A camera over a counter where people leave leftover food. Someone presses a button and a photo goes to an email list. In 2016 it was on the third floor, the live image needed a Media Lab login, and it also had a Slack channel ([Atlas Obscura, 2016](https://atlasobscura.com/articles/an-afternoon-with-mits-most-important-invention)). In 2024 a student wrote a bot that watched the camera and posted to Slack when it saw food ([Gentinetta, 2024](https://joris-gentinetta.github.io/projects/foodcam)). Both are old or personal accounts, so the details may have changed.

**What that means for the fly.** Nothing about the foodcam can be read from the public internet. The fly needs one of these, and only someone in the lab can say which exists today:

| Route | What the Pi would do | What it needs |
|---|---|---|
| **A. The email list** | Check a mailbox every minute. A new foodcam email means "food was put out at this time". | A mailbox made only for the fly, subscribed to the list. Not a person's mailbox. |
| **B. The Slack channel** | Receive the channel's new messages. | Permission from whoever runs the lab's Slack to add a small app that reads that one channel. |
| **C. The camera itself** | Look at the image and decide whether there is food. | Access to the image from the Pi, and a model that recognises food. The heaviest route. |

Route A is the simplest: the button press is already the signal, so the fly does not have to look at any picture.

**How it plugs in, whichever route.** The route only has to write one small file when food is put out (`state/foodcam.json`, with the time). The fly mentions the foodcam only while that time is less than 10 minutes ago. Food there goes fast, and an old fact sends people to an empty counter.

To see it work by hand: `python -m fly_integration.sources.foodcam --now`

## 2. Lab calendar

`sources/events.py` reads the public events page.

- **Source:** `https://www.media.mit.edu/events/?filter=upcoming`. Public events only. The lab's internal calendars are not used.
- **What it reads:** title, date, start and end time from the list. The room (for example `E14-633`, so level 6) is only on each event's own page, so each new event costs one more request, once.
- **Being polite to the site:** its `robots.txt` allows `/events/` and asks for 10 seconds between requests. The script waits 10 seconds before each event page. The first read takes about a minute. It runs in the background, never during a ride.

Try it, with internet:

```bash
python fly_integration/sources/events.py --check
```

It prints every event it understood, then what the fly would know today. **This is the one check that could not be run here:** the script was written from the page as read in a browser on 13 December, and tested against copies of that structure, but it has not yet fetched the page by itself. Run it once and compare with the website.

Three things to know:

1. **There are few events.** On 13 December the page listed five. Two were programmes that run for weeks. On most rides there is nothing "today", so the fly uses the next event, or another topic.
2. **Long events are kept apart.** An exhibition that lasts a month is not news.
3. **Not every event is in the building.** Those have a place but no room, and the fly does not send anyone to a level for them.

The Pi's clock must be on Boston time (`sudo timedatectl set-timezone America/New_York`), or "today" will be wrong in the evening.

## 3. Latency: does the line fit in the ride?

`python fly_integration/timing_budget.py` adds up the seconds of a ride.

| Step | Seconds | Source |
|---|---|---|
| Saying a line | 0.3 + 0.32 per word | `estimate.seconds_per_word` in Fly on the Wall's `config.yaml` |
| The rider hears the question and answers | 1.5 | Claude's estimate |
| Silence that ends the answer | 0.6 | `vad.end_silence_ms` |
| Speech to text | 0.9 | The comment in `config.yaml` for `tiny.en` on the Pi 5 |
| Answer heard, to first sound of a line written live | 1.7 | The example timing line in Fly on the Wall's README |
| Ride, doors closed to doors open | 10, 14, 18 for 1, 2, 3 floors | The digital twin (4 s per floor + 6 s). **Not measured.** |

In seconds after the doors close:

| How the opening line is made | Line finished at | 1 floor (10 s) | 2 floors (14 s) | 3 floors (18 s) |
|---|---|---|---|---|
| Written live, 18 words | 11.8 | too late | fits | fits, and time for a reply |
| Prepared before, 18 words | 11.3 | too late | fits | fits, and time for a reply |
| Prepared before, 12 words | 9.4 | fits, just | fits | fits, and time for a reply |
| Prepared before, 12 words, floor not asked | 4.1 | fits, and time for a reply | same | same |

1. **The question about the floor is the expensive part:** about 5 seconds before the fly has said anything of its own.
2. **Words cost more than the model.** Six words fewer saves 1.9 seconds. Preparing the line ahead saves 0.5 seconds on a good network.
3. **A one-floor ride has room for one short line and nothing else.**
4. **The fly does not know how long the ride is.** It learns the destination but not the floor it starts from. So the line has to be short always.

**To do (anyone, 10 minutes):** time real rides with a phone stopwatch, from doors fully closed to doors starting to open, three times each for 1, 2 and 3 floors. Put the numbers in `RIDE_SECONDS` at the top of `timing_budget.py`.

## 4. No Wi-Fi in the elevator

A ride does not need the network:

| Part of the ride | Needs the network? |
|---|---|
| Hearing, and turning speech into text | No. Runs on the Pi. |
| "Which floor are you going to?" | No. Voiced once and kept. |
| The opening line | No. Prepared ahead, or built from a template. |
| Music, movement, the ride table | No. |
| The one reply to what the rider said | **Yes.** If it fails, the fly stays quiet and the table says so. |
| Weather, events | Not during the ride. Read in the background, with a time stamp. |

**Measuring the real elevator.** `tools/net_probe.py` tries to reach the model's server once a second and writes the result to a file.

```bash
python fly_integration/tools/net_probe.py --label elevator
```

Take the Pi on its battery, ride up and down a few times, and press Ctrl+C. While it runs you can type a word and press Enter to mark a moment (`in`, `closed`, `open3`). At the end it prints how often it worked and the longest time with no network.

**To do:** run the probe in the elevator, and decide which network the Pi will use once it is on the wall. The code comments in Fly on the Wall mention a phone hotspot, which will not stay in an elevator.

## Files

```
fly_integration/
  README.md            this page
  ride.py              the ride: start here
  ride_config.yaml     the numbers of a ride
  decide.py            which intervention; what "three" and "shh" mean
  lines.py             the prompt, lines prepared ahead, templates
  context.py           what the fly knows, gathered in the background
  building.json        the directory by level (copy of website/fly-building.json)
  ridelog.py           one row per ride, in a .csv table
  elevator_sounds.py   hears the floor beep
  example_rides_made_up.csv   what the table looks like. Invented rows.
  sounds.py            the elevator music and the short sound
  sources/             events.py, weather.py, foodcam.py
  tools/net_probe.py   measures the network in the elevator
  timing_budget.py     adds up the seconds of a ride
  tests/               53 checks
  state/               made when it runs: caches and the ride table. Not committed.
```
