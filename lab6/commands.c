#include "commands.h"
#include <stdint.h>
#include "ultrasonic.h"
#include "stringHelpers.h"
#include "uart0.h"
#include "pwm.h"
#include "wait.h"

/*
 * COMMAND LIST 
 * upd <percentage>; updates duty cycle to explicitly set percentage. range (0% - 100%)
 * inc; increments the current duty cycle by 1%
 * dec; decrements the current duty cycle by 1%
*/

#define UPD_MINARGS 1
#define INC_MINARGS 0
#define DEC_MINARGS 0
#define MAX_DUTY    100
#define SAMPLES     5

static char distStr[11], dutyStr[11];

static uint32_t duty = 0, mmDist = 0;


// print functions
static void printDuty(char *duty) {
    putsUart0("Duty: ");
    putsUart0(duty);
    putsUart0(" %\r\n");
}

static void print2UartValid(char *dist, char *duty) {
    putsUart0("Distance: ");
    putsUart0(dist);
    putsUart0(" mm  ");
    printDuty(duty);
}

// public functions

void printStatus() {

    int2String(pwmGetDuty(), dutyStr);
    
    // take the distance reading at that point
    if(mmAvgMeasuredDistance(&mmDist, SAMPLES)) {
        int2String(mmDist, distStr);
        print2UartValid(distStr, dutyStr);
    }
    else {
        putsUart0("Distance out of range.  ");
        printDuty(dutyStr);
        return;
    }
}

void processCommand(void) {

    USER_DATA data; 

    // get the command from the UART
    // store the string in the struct
    getsUart0(data.buffer, MAX_CHARS);

    // parse the string to get the commands
    parseFields(&data);

    // edge check if it was an empty line
    if (data.fieldCount == 0) return;

    // if it has commands
    // if command == upd
    if (isCommand(&data, "upd", UPD_MINARGS)) {
        
        // check first arg is not a number & is <= MAX_DUTY upper range
        if(!string2Uint(getFieldString(&data, 1), &duty, MAX_DUTY)) {
            putsUart0("Invalid duty\r\n");
            return;
        }

        // if valid, duty will be updated to new percentage
        pwmSetDuty(duty);
    }

    else if (isCommand(&data, "inc", INC_MINARGS)) pwmIncDuty(); 
    else if (isCommand(&data, "dec", DEC_MINARGS)) pwmDecDuty();

    // sink for other commands not expected
    else {
        putsUart0("Invalid command\r\n");
        return; 
    }

    //wait for the motor to adjust and settle fan speed 
    waitMicrosecond(1000000); // 1s wait

    printStatus();
}
