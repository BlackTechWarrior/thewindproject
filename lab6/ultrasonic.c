
#include "ultrasonic.h"
#include "gpio.h"
#include "wait.h"
#include "timer.h"

#define ECHO_MASK   PIN0 //PE0
#define TRIG_MASK   PIN1 //PE1

volatile bool echoReady;
volatile uint32_t echoWidthDuration, echoStartTime;

void echoInterruptISR(uint8_t mask) {
    // read the time value on interrupt entry
    uint32_t currentTime = timerRead();

    // pin is high -> rising edge
    if (gpioRead(PORTE, ECHO_MASK)) echoStartTime = currentTime;

    // falling edge case
    else {
        echoWidthDuration = currentTime - echoStartTime;
        echoReady = true; // a completed measurement is ready to read
    }
}

void triggerSensor(void) {
    echoReady = false;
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

bool mmAvgMeasuredDistance(uint32_t *mmDist, uint8_t samples) {
    uint32_t sum = 0, count = 0;

    while (samples > 0) {
        triggerSensor();
        waitMicrosecond(60000); 

        if (echoReady) {
            // distance =  ticks * period * speed of sound 
            // =  (ticks * 25 ns * 343,000 mm/s) / 2 
            // =  ticks * 343 / 80000
            uint32_t distance = (echoWidthDuration * 343) / 80000;
            sum += distance;
            count++;
        }
        samples--;
    }

    if (count == 0) return false;

    else *mmDist = sum / count;
    return true;
}