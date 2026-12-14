/*
    Vertical Wind Tunnel: holds the plunger at a target height with PID

    ultrasonic (lab 5) at the top measures the plunger, the PID runs here on the
    TM4C123, and the PWM (lab 6) through the L298N sets the fan speed.
    SW1 / SW2 move the target up / down 10 mm (one ring), the gains are tuned
    live from the terminal (see commands.c for the keys).

    Hardware:
        Fan PWM: PF1 (M1PWM5) -> L298N ENA, PD2 -> IN1, PD3 -> IN2
        ECHO:    PE0 <- RCWL-1601 echo (both-edge interrupt, ultrasonic.c)
        TRIG:    PE1 -> RCWL-1601 trigger
        SW1:     PF4, SW2: PF0
        UART0:   PA0 / PA1 -> virtual COM port, 115200 baud

    Limitations:
        - the bottom (plunger resting, fan off) is measured once at reset, so the
          plunger has to be sitting on the bottom when the board starts
        - DT is fixed: the loop has to finish its work inside LOOP_US
*/

#include <stdint.h>
#include <stdbool.h>
#include "clock.h"
#include "gpio.h"
#include "timer.h"
#include "pwm.h"
#include "uart0.h"
#include "stringHelpers.h"
#include "ultrasonic.h"
#include "pid.h"
#include "commands.h"

#define IN1_MASK    PIN2 // PD2
#define IN2_MASK    PIN3 // PD3
#define SW2_MASK    PIN0 // PF0
#define SW1_MASK    PIN4 // PF4

// timing (WTIMER0 counts up at 40 MHz: 40 ticks per us)
#define LOOP_US         30000                   // 30 ms control loop
#define LOOP_TICKS      (LOOP_US * 40)
#define DT              (LOOP_US / 1e6f)        // loop time in seconds for the PID
#define ECHO_TIMEOUT_US 10000                   // give up on an echo after 10 ms
#define PRINT_EVERY     7                       // status every 7 loops = ~0.2 s

#define TARGET_STEP     10  // mm per button press, one ring
#define BOTTOM_SAMPLES  10  // readings averaged for the bottom distance
#define MAX_MISSES      10  // missed echoes in a row (0.3 s) before the fan is cut

// RCWL-1601 can't see closer than ~2 cm, so the target stays this far below the sensor.
// a sensor limit, not a tunnel size: the top end still comes from the measured bottom
#define SENSOR_MIN_MM   30

// starting gains, tune them live (units: %fan per mm, per mm*s, per mm/s)
#define KP_START        0.15f
#define KI_START        0.10f
#define KD_START        0.15f
#define TAU_START       0.10f   // s

// sets up the motor driver direction pins and the two on-board buttons
static void initPins(void) {

    // IN1 high, IN2 low -> fan blows up
    gpioStruct_t motor = {
        .port = PORTD,
        .pins = IN1_MASK | IN2_MASK,
        .digital_pins = IN1_MASK | IN2_MASK,
        .output_pins = IN1_MASK | IN2_MASK
    };
    initGpio(&motor);
    gpioWrite(PORTD, IN1_MASK | IN2_MASK, IN1_MASK);

    // buttons pull to ground, so pull-ups on. PF0 gets unlocked inside initGpio.
    // PF1 isn't in .pins so the PWM's AFSEL setup on it is left alone
    gpioStruct_t buttons = {
        .port = PORTF,
        .pins = SW1_MASK | SW2_MASK,
        .digital_pins = SW1_MASK | SW2_MASK,
        .pullup_pins = SW1_MASK | SW2_MASK
    };
    initGpio(&buttons);
}

// keeps x inside lo - hi
static int32_t clampInt(int32_t x, int32_t lo, int32_t hi) {
    if (x < lo) return lo;
    if (x > hi) return hi;
    return x;
}

int main(void) {

    uint32_t loopStart, distance, bottom;
    int32_t height = 0, target = 0, maxTarget;
    bool sw1, sw2, sw1Last = false, sw2Last = false;
    uint8_t misses = 0, printCount = 0;
    char str[11];

    // init modules first, the echo interrupt gets armed in initUltrasonicSensor
    initSystemClockTo40Mhz();
    initUart0(); // terminal for prints and tuning keys
    initWTimer(); // free-running counter: echo timing + the fixed loop period
    initUltrasonicSensor();
    initPins();
    initPwm(); // ENA starts at 0 %, fan off

    putsUart0("\r\nVertical Wind Tunnel\r\n");

    // bottom = distance to the plunger resting with the fan off. every height is
    // measured from here, so nothing about the tunnel size is hard-coded
    while (!mmAvgMeasuredDistance(&bottom, BOTTOM_SAMPLES)) {
        putsUart0("No echo, check the sensor... retrying\r\n");
    }
    maxTarget = (int32_t)bottom - SENSOR_MIN_MM;

    putsUart0("Bottom: ");
    int2String(bottom, str);
    putsUart0(str);
    putsUart0(" mm\r\n");
    printHelp();

    pidStruct_t pid = {
        .kp = KP_START,
        .ki = KI_START,
        .kd = KD_START,
        .tau = TAU_START,
        .dt = DT,
        .outMin = 0,   .outMax = 100,
        .intMin = 0,   .intMax = 100
    };
    pidReset(&pid, 0); // plunger is on the bottom -> height 0
    printGains(&pid);

    while (true) {
        loopStart = timerRead();

        // 1. distance -> height above the bottom (sensor is on top, so closer = higher)
        if (mmMeasuredDistance(&distance, ECHO_TIMEOUT_US)) {
            height = (int32_t)bottom - (int32_t)distance;

            // coming back from a fan cut: start the PID fresh from where the plunger is
            if (misses >= MAX_MISSES) pidReset(&pid, (float)height);
            misses = 0;
        }
        // missed echo: keep the last height for this loop (the PID just holds)
        else if (misses < MAX_MISSES) {
            misses++;
            if (misses == MAX_MISSES) putsUart0("Lost the plunger, fan off\r\n");
        }

        // 2. buttons: act once per press (pins read 0 when pressed).
        //    sampling every 30 ms already skips the bounce
        sw1 = !gpioRead(PORTF, SW1_MASK);
        sw2 = !gpioRead(PORTF, SW2_MASK);
        if (sw1 && !sw1Last) target = clampInt(target + TARGET_STEP, 0, maxTarget);
        if (sw2 && !sw2Last) target = clampInt(target - TARGET_STEP, 0, maxTarget);
        sw1Last = sw1;
        sw2Last = sw2;

        // 3. keyboard: only read when a key is already waiting, so the loop never blocks
        if (kbhitUart0()) processKey(getcUart0(), &pid);

        // 4. PID -> fan. if the sensor's been lost for a while, cut the fan instead
        if (misses >= MAX_MISSES) {
            pidReset(&pid, (float)height);
            pwmSetDutyFloat(0);
        }
        else pwmSetDutyFloat(pidUpdate(&pid, (float)target, (float)height));

        // 5. status about every 0.2 s
        if (++printCount >= PRINT_EVERY) {
            printCount = 0;
            printStatus(height, target, &pid);
        }

        // 6. wait out the rest of the 30 ms so DT stays fixed
        while (timerRead() - loopStart < LOOP_TICKS);
    }
}
