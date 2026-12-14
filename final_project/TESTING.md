# Vertical Wind Tunnel: Testing and Demo Guide

## 1. Setup

**Wiring** (also listed at the top of `main.c`):

| Signal   | Pin | Goes to                    |
|----------|-----|----------------------------|
| Fan PWM  | PF1 | L298N ENA                  |
| IN1      | PD2 | L298N IN1                  |
| IN2      | PD3 | L298N IN2                  |
| ECHO     | PE0 | RCWL-1601 echo             |
| TRIG     | PE1 | RCWL-1601 trigger          |
| SW1 / SW2| PF4 / PF0 | on-board buttons     |
| UART0    | PA0 / PA1 | USB virtual COM port |

**Build and flash:** open the project in CCS, build it, then Debug (the `.launches` config already targets the TM4C123). Press Resume to run.

**Terminal:** 115200 baud, 8N1, no flow control. Use PuTTY, the CCS terminal, or on Linux:
```
screen /dev/ttyACM0 115200
```
Keys are sent one at a time, so you don't press Enter.

## 2. Startup

1. **Rest the plunger on the bottom** before you reset the board. The bottom distance is measured once at startup, and every height is measured from that point.
2. Reset the board. You should see:
   ```
   Vertical Wind Tunnel
   Bottom: <distance to the resting plunger> mm
   keys: q/a Kp  w/s Ki  e/d Kd  r/f tau  (+/-, CAPS = 10x step)
   ...
   Kp: 0.150  Ki: 0.100  Kd: 0.150  tau: 0.100 s
   ```
3. A status line prints about every 0.2 s:
   ```
   h: 0 mm  t: 0 mm  e: 0 mm  fan: 0.0 %  |  Kp 0.150 Ki 0.100 Kd 0.150 tau 0.100
   ```
   `h` = height, `t` = target, `e` = error, `fan` = PWM duty.

If it repeats `No echo, check the sensor... retrying`, check the ECHO and TRIG wiring and the sensor's 5 V supply.

## 3. Controls

| Key | Action                 |
|-----|------------------------|
| `q` / `a` | Kp up / down     |
| `w` / `s` | Ki up / down     |
| `e` / `d` | Kd up / down     |
| `r` / `f` | tau up / down    |
| Shift + key | 10x step (e.g. `Q` = Kp +0.10) |
| `p` | print the gains        |
| `?` | print the help text    |
| SW1 | target up 10 mm (one ring)   |
| SW2 | target down 10 mm (one ring) |

The fine steps are 0.01 for Kp, Ki and Kd, and 0.005 s for tau. Gains never go below 0.

## 4. Test checklist

Run through these before the demo. Each one maps to a requirement in the assignment.

| # | Test | What to do | Expected |
|---|------|-----------|----------|
| 1 | Sensor | Lift the plunger by hand with the fan off (target 0) | `h` goes up roughly 10 mm per ring |
| 2 | Step up | Press SW1 a few times | `t` goes up 10 mm per press; the plunger rises and settles at each ring |
| 3 | Step down | Press SW2 | `t` drops 10 mm per press; the plunger settles lower |
| 4 | Target limits | Hold SW2 at 0, then press SW1 many times | `t` never goes below 0 or past the top (sensor can't see closer than 30 mm) |
| 5 | Live tuning | Press `q`, `a`, `w`, `s`, `e`, `d`, `r`, `f` | Gains reprint after **every** key; the loop keeps running (no freeze) |
| 6 | Coarse step | Press `Q` then `A` | Kp changes by 0.10 and comes back |
| 7 | Anti-windup | Hold the plunger down for ~3 s with the target above it, then let go | `fan` pins at 100 %, and on release the plunger rises **without a big overshoot** |
| 8 | D filter | Raise tau with `r`/`R` and watch the `fan` value | `fan` jitters less as tau goes up |
| 9 | Settling | Leave it at one target for ~10 s | `e` stays within a few mm with very little oscillation |

## 5. Tuning tips

- Start from the default gains. **Ki is what finds the hover duty**; P alone leaves a steady error because the fan needs some duty just to hold the plunger up.
- Oscillates or bounces: lower Kp (`a`) or raise Kd (`e`).
- Slow to reach the target or sits below it: raise Ki (`w`).
- Overshoots after a step: raise Kd (`e`) or lower Ki (`s`).
- Fan value is jittery: raise tau (`r`).
- Write down the gains that work best and put them in `KP_START` / `KI_START` / `KD_START` / `TAU_START` in `main.c`, so the board starts tuned.

## 6. Demo script (about 2 minutes)

1. Show the plunger resting on the bottom, then reset. Point out the `Bottom:` reading (the tunnel size is measured, not hard-coded).
2. Press SW1 three or four times, pausing at each ring so it settles. Point at `e` near 0.
3. Press SW2 to bring it back down a couple of rings.
4. Tune live: press `q` a few times and show the gains printing after each key while the plunger keeps hovering. Undo with `a`.
5. Anti-windup: hold the plunger down, show `fan: 100.0 %`, release, and show it comes back without shooting to the top.
6. Raise and lower tau to show the D filter smoothing the fan output.
7. Mention the design points: PID in `pid.c`, integrator clamp plus conditional integration (anti-windup), low-pass filtered D on the measurement, fixed 30 ms loop, and keys read with `kbhitUart0()` so the loop never blocks.
