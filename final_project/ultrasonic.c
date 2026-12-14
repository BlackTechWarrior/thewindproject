
/* RCWL-1601 ultrasonic driver, echo timed by the WTIMER0 free-running counter on both edges */

#include "ultrasonic.h"
#include "gpio.h"
#include "wait.h"
#include "timer.h"

#define ECHO_MASK   PIN0 //PE0
#define TRIG_MASK   PIN1 //PE1

#define TICKS_PER_US    40 // WTIMER0 runs at the 40 MHz system clock

volatile bool echoReady, echoStarted;
volatile uint32_t echoWidthDuration, echoStartTime;

void echoInterruptISR(uint8_t mask) {
    // read the time value on interrupt entry
    uint32_t currentTime = timerRead();

    // pin is high -> rising edge
    if (gpioRead(PORTE, ECHO_MASK)) {
        echoStartTime = currentTime;
        echoStarted = true;
    }

    // falling edge case, only counts if its rising edge came after the last trigger.
    // otherwise it's the tail of an old pulse that timed out (e.g. no object = ~38 ms pulse)
    else if (echoStarted) {
        echoWidthDuration = currentTime - echoStartTime;
        echoReady = true; // a completed measurement is ready to read
        echoStarted = false;
    }
}

void triggerSensor(void) {
    echoReady = false;
    echoStarted = false; // forget any half-seen pulse from before
    gpioWrite(PORTE, TRIG_MASK, TRIG_MASK); //start high before readings
    waitMicrosecond(10); // hold for 10 us
    gpioWrite(PORTE, TRIG_MASK, 0); //force low 
}

void initUltrasonicSensor(void) {

    // create a gpio struct
    gpioStruct_t ultrasonic = {
        .port = PORTE, 
        .pins = ECHO_MASK | TRIG_MASK,
        .output_pins = TRIG_MASK,
        .digital_pins = ECHO_MASK | TRIG_MASK,
        .inten_be_pins = ECHO_MASK
    };

    // registering first to fill the gpio pointer callback matrix 
    gpioRegisterCallback(PORTE, ECHO_MASK, echoInterruptISR);

    // initialize it
    initGpio(&ultrasonic); 
}

// distance =  ticks * period * speed of sound / 2 (there and back)
//           =  (ticks * 25 ns * 343,000 mm/s) / 2
//           =  ticks * 343 / 80000
// max echo the sensor gives is ~38 ms = 1.52M ticks, * 343 still fits in 32 bits
static uint32_t ticksToMm(uint32_t ticks) {
    return (ticks * 343) / 80000;
}

bool mmAvgMeasuredDistance(uint32_t *mmDist, uint8_t samples) {
    uint32_t sum = 0, count = 0;

    while (samples > 0) {
        triggerSensor();
        waitMicrosecond(60000); 

        if (echoReady) {
            sum += ticksToMm(echoWidthDuration);
            count++;
        }
        samples--;
    }

    if (count == 0) return false;

    else *mmDist = sum / count;
    return true;
}

// single reading for the control loop: trigger, then poll until the echo ISR
// says the pulse is done or timeoutUs passes. unlike the averaging one above,
// this only blocks as long as the echo actually takes (~3 ms for 0.5 m)
bool mmMeasuredDistance(uint32_t *mmDist, uint32_t timeoutUs) {
    uint32_t start = timerRead();
    uint32_t timeoutTicks = timeoutUs * TICKS_PER_US;

    triggerSensor();

    // unsigned subtraction keeps working when the counter wraps
    while (!echoReady) {
        if (timerRead() - start > timeoutTicks) return false; // no echo, out of range
    }

    *mmDist = ticksToMm(echoWidthDuration);
    return true;
}
