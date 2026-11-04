#include <stdbool.h>
#include <stdint.h>
#include "gpio.h"
#include "clock.h"
#include "timer.h"
#include "uart0.h"
#include "wait.h"
#include "tm4c123gh6pm.h"
#include "stringHelpers.h"

volatile uint32_t echoStartTime, echoWidthDuration;
volatile bool echoReady;

void echoInterruptISR(void) {
    // read the time value on interrupt entry
    uint32_t currentTime = timerRead();

    // pin is high -> rising edge
    if (gpioRead(ECHO_MASK)) echoStartTime = currentTime;

    // falling edge case
    else {
        echoWidthDuration = currentTime - echoStartTime;
        echoReady = true; // a completed measurement is ready to read
    }

    GPIO_PORTE_ICR_R = ECHO_MASK; // clear the interrupt
}

void triggerSensor(void) {
    echoReady = false; // discard any old result
    gpioWrite(TRIG_MASK, TRIG_MASK); // TRIG high
    waitMicrosecond(10); // hold for 10 us
    gpioWrite(TRIG_MASK, 0); // TRIG back low
}

void printDistance(char* str) {
    putsUart0("Distance: ");
    putsUart0(str);
    putsUart0(" mm\r\n");
}

int main(void) {

    // init modules first, arm the interrupt last
    initSystemClockTo40Mhz();
    initGpio();
    initUart0();
    initWTimer();
    nvicEchoPinEnable();

    char buf[11];

    while (true) {
        triggerSensor();
        waitMicrosecond(60000);  // 60 ms wait between reads

        if (echoReady) {
            // distance =  ticks * period * speed of sound 
            //          =  (ticks * 25 ns * 343,000 mm/s) / 2 
            //          =  ticks * 343 / 80000
            uint32_t distance = (echoWidthDuration * 343) / 80000;
            int2String(distance, buf);
            printDistance(buf);
        }
        else {
            putsUart0("Distance: out of range\r\n");
        }
    }
}