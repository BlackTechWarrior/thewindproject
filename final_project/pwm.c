/* func implementation */

#include "pwm.h"
#include "tm4c123gh6pm.h"

#define M1PWM5_MASK (1 << 1) //pf1
#define LOAD_VAL    9999 // 10000 - 1

static uint8_t currentDuty = 0;

static float currentDutyF = 0; // exact duty the PID asked for

// writes the high time (in pwm clock counts, 0 to LOAD_VAL + 1) to the generator
static void writeHighTime(uint16_t h_time) {

    //if the high time is 0
    if (h_time == 0) PWM1_ENABLE_R &= ~PWM_ENABLE_PWM5EN; // forces the output low as it's disabled

    // if high time is between 0 - full period (not inclusive)
    else if (h_time <= LOAD_VAL) {
        PWM1_2_CMPB_R = (LOAD_VAL - h_time);
        PWM1_ENABLE_R |= PWM_ENABLE_PWM5EN;
    }

    // if full period (100%)
    else {
        PWM1_2_CMPB_R = 0;
        PWM1_ENABLE_R |= PWM_ENABLE_PWM5EN;
    }
}

bool pwmSetDuty(uint8_t percentage) {
    // edge case if percentage is greater than 100
    // since it's unsigned no need to check for the negative case
    if (percentage > 100) return false; 

    writeHighTime((percentage * (LOAD_VAL + 1)) / 100);

    currentDuty = percentage;
    currentDutyF = percentage;
    return true;
}

void pwmSetDutyFloat(float percentage) {
    // clamp instead of failing, the PID output can go anywhere
    if (percentage < 0) percentage = 0;
    if (percentage > 100) percentage = 100;

    // + 0.5 rounds to the nearest count instead of always down
    writeHighTime((uint16_t)(percentage * (LOAD_VAL + 1) / 100 + 0.5f));

    currentDutyF = percentage;
    currentDuty = (uint8_t)(percentage + 0.5f); // keep the whole-percent copy in sync for inc/dec
}

bool pwmIncDuty(void) { 
    return (currentDuty < 100) ? pwmSetDuty(currentDuty + 1) : false;
}

bool pwmDecDuty(void) { 
    return (currentDuty > 0) ? pwmSetDuty(currentDuty - 1) : false;
}

void initPwm(void) {

    // using M1PWM5
    // wake the clock for module 1 and delay for it to take effect
    SYSCTL_RCGCPWM_R |= SYSCTL_RCGCPWM_R1; 
    SYSCTL_RCGCGPIO_R |= SYSCTL_RCGCGPIO_R5;
    __delay_cycles(3);

    // enable the related gpio registers for pf1
    GPIO_PORTF_DEN_R |= M1PWM5_MASK;    
    GPIO_PORTF_AFSEL_R |= M1PWM5_MASK; 
    GPIO_PORTF_PCTL_R &= ~GPIO_PCTL_PF1_M; // clear bits
    GPIO_PORTF_PCTL_R |= GPIO_PCTL_PF1_M1PWM5;

    // enable the rcc if it needs to use the divider pg. 254 in the DS
    // load is 16 bits, so 2^16 - 1 = 65535 is the max number. 
    // at the 500Hz required, with sysclk of 40MHz 79999 > max
    // pwm clock = 5MHz
    SYSCTL_RCC_R &= ~SYSCTL_RCC_PWMDIV_M; // clear any divisor if any
    SYSCTL_RCC_R |= (SYSCTL_RCC_USEPWMDIV | SYSCTL_RCC_PWMDIV_8);

    // disable PWM module generator for setup
    PWM1_2_CTL_R = 0; 

    // count-down mode, with action @ load == drive high, 
    // action @ cmpb == drive low
    PWM1_2_GENB_R = PWM_2_GENB_ACTLOAD_ONE | PWM_2_GENB_ACTCMPBD_ZERO;

    // for a target freq of 500Hz set load value to fPWM,clk/fPWM,out
    // load == 10000 - 1 (0-inclusive) ie., 9999
    PWM1_2_LOAD_R = LOAD_VAL; 

    // enable the module ctl
    PWM1_2_CTL_R = PWM_2_CTL_ENABLE;

    // set the pulse width, starting at a 0% duty cycle using the setDuty function
    pwmSetDuty(0);

}

uint8_t pwmGetDuty(void) { return currentDuty; } // returns a value between 0 to 100 (inclusive) of current duty cycle
float pwmGetDutyFloat(void) { return currentDutyF; } // same, but the exact value the PID last set


