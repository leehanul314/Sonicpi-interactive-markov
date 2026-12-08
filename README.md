# Sonic Pi Interactive Markov Music

**Design and Implementation of an Interactive Music Generation Algorithm Based on Sonic Pi**
Master's thesis, Lee Haneul, Dept. of New Media Music, Graduate School, Sangmyung University (2027)

A real-time music generation system for [Sonic Pi](https://sonic-pi.net/) that responds to external input while keeping the composer's design intact. Music is controlled by three Markov chains whose transition weights are written by the composer. External input decides **when** the music changes; the weights decide **where** it goes.

## How it works

- **Three Markov chains**
  - **Mode (7×7):** moves between the scale degrees of one mode chosen at session start, so each degree brings out a different modal color.
  - **Note duration (6×6):** centered on 0.5 and 0.75 beats; repeated 0.75 beats create syncopation.
  - **Accompaniment pattern (6×6):** favors contrasting patterns so the texture keeps changing.
  - A 10% random transition is mixed into every chain to reduce predictability.
- **Cadences:** every 8 bars, bar 7 builds tension (V7, long notes, block chords) and bar 8 resolves it with a probabilistic cadence (authentic : half : deceptive = 60 : 30 : 10). The final cadence leaves out the deceptive cadence (70 : 30).
- **External input:** a number sent over OSC (`/number`) triggers one transition immediately. Input that arrives during a cadence is held so the cadence is not broken. Non-numeric input is filtered out before it reaches Sonic Pi.
- **Continuous play:** without input, the music still moves forward with one transition per bar.

    Python (input) ──OSC /number──▶ Sonic Pi (sonicpi_live.rb)
           ▲                                  │
           └──── OSC /ack, /transition ───────┘   (logs for verification)

## Files

| File | Description |
|---|---|
| `sonicpi_live.rb` | Main Sonic Pi code: Markov chains, cadence logic, melody and accompaniment |
| `live_monitor.py` | Sends numbers to Sonic Pi (manual or automatic input) and logs the responses |
| `auto_sender_live.py` | Automatic verification: sends inputs during real playback, collects the transitions Sonic Pi actually chose, and runs the chi-square tests and latency report |
| `data/transitions_20261015_160221.csv` | Transition log used in the thesis (1,509 transitions) |
| `data/rtt_20261015_160221.csv` | Round-trip latency log used in the thesis (304 inputs) |

## Requirements

- Sonic Pi 4.x
- Python 3.8+
- python-osc (`pip install python-osc`)

## Usage

1. Open `sonicpi_live.rb` in Sonic Pi and press **Run**.
2. Send input from Python:

    python3 live_monitor.py          # type numbers by hand
    python3 live_monitor.py auto     # random input every 5–15 seconds
    python3 live_monitor.py stats    # print statistics from the saved logs

3. To reproduce the verification (Sonic Pi is switched to 9× speed automatically):

    python3 auto_sender_live.py           # 9× speed (default)
    python3 auto_sender_live.py 1         # real speed
    python3 auto_sender_live.py 9 1000    # 9× speed, 1,000 transitions per matrix

Ports: Python → Sonic Pi `4560`, Sonic Pi → Python `5005` (both on `127.0.0.1`).

## Results

Measured on the running system, not a simulation.

- **Transition probabilities:** 503 transitions per matrix (1,509 in total). Chi-square goodness-of-fit tests per starting state found no significant difference from the designed probabilities in all 19 states (Bonferroni-corrected α = 0.0026).
- **Cadence hold:** of 304 inputs, 229 triggered an immediate transition and 75 (24.7%) were held during cadences, matching the 25% share of cadence bars.
- **Latency:** no input was lost. Round-trip latency median 7.34 ms, 95th percentile 13.31 ms; 88.2% of inputs were processed within 10 ms. Mean processing time inside Sonic Pi was 2.65 ms.

## Citation

이하늘, 「Sonic Pi 기반 인터랙티브 음악 생성 알고리즘 설계 및 구현」, 석사학위논문, 상명대학교 일반대학원, 2027.
