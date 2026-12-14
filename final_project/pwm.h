
/* extremely lean duty cycle adjustable pwm module */
/* hardcoded to the specifications of the M1PWM5 as per the lab doc */

#ifndef PWM_H_
#define PWM_H_

#include <stdint.h>
#include <stdbool.h>

// used to set up the base of the PWM driver
void initPwm(void);

// used to set the PWM duty cycle (must be a number between 0 to 100)
bool pwmSetDuty(uint8_t percentage);
bool pwmIncDuty(void); 
bool pwmDecDuty(void);

// used by the PID: full 0.01% resolution instead of whole percents,
// clamps anything outside 0 - 100 instead of rejecting it
void pwmSetDutyFloat(float percentage);

// used to get the current PWM duty cycle percentage
uint8_t pwmGetDuty (void);
float pwmGetDutyFloat (void);

#endif /* PWM_H_ */