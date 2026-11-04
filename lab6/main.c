
// #include <stdint.h>
#include <stdbool.h>
#include "gpio.h"
#include "timer.h"
#include "pwm.h"
#include "wait.h"
#include "uart0.h"
#include "commands.h"
#include "ultrasonic.h"
#include "clock.h"

#define IN1_MASK    PIN2 //PD2
#define IN2_MASK    PIN3 //PD3

// intergration
int main () {

    initSystemClockTo40Mhz();
    initUart0(); // sets up the terminal to comm from the driver, sensor, board
    initWTimer(); // sets up the timer module for the ultrasonic math computation
    initUltrasonicSensor(); // self-explanatory lol

    // sets up the IN pins for the motor driver
    gpioStruct_t cfg = {
        .port = PORTD,
        .pins = IN1_MASK | IN2_MASK,
        .digital_pins = IN1_MASK | IN2_MASK,
        .output_pins = IN1_MASK | IN2_MASK
    };
    initGpio(&cfg);
    gpioWrite(PORTD, IN1_MASK, IN1_MASK);
    gpioWrite(PORTD, IN2_MASK, 0);

    initPwm(); // sets up the ENA pin of the motor driver

    while (true) {
        // if the receive buffer is empty
        if (!kbhitUart0()) {
            waitMicrosecond(1000000); //1s wait
            printStatus();
        }

        // if started typing wait for an enter to process command
        // printStatus is called in that function
        else {
            processCommand();
        }
    }

    //return 0;
}
