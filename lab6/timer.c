#include "timer.h"
#include "tm4c123gh6pm.h"

void initWTimer(void) {

    //enable clock
    SYSCTL_RCGCWTIMER_R |= SYSCTL_RCGCWTIMER_R0; //(1 << 0)
    __delay_cycles(3);

    //config the timer module

    //disable first
    WTIMER0_CTL_R &= ~TIMER_CTL_TAEN; 

    //write config reg value
    WTIMER0_CFG_R = TIMER_CFG_16_BIT; //in a wide timer, this selects the indv 32-bit half
    
    WTIMER0_TAMR_R = TIMER_TAMR_TAMR_PERIOD | TIMER_TAMR_TACDIR; //periodic & count up

    WTIMER0_TAILR_R = 0XFFFFFFFF; //since we are counting up, 
                                  //this is the explicit 32-bit upper bound value before timer needs to wrap around

    WTIMER0_CTL_R |= TIMER_CTL_TAEN; //enable the timer back
}

uint32_t timerRead(void) {
    return WTIMER0_TAV_R;
}