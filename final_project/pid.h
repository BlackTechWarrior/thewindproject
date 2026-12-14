/*
    PID controller with integrator clamping (anti-windup) and a low-pass filtered D term

    anti-windup is two parts: I stops growing while the output is pinned at 0 / 100 %
    in the same direction, and I itself is clamped to intMin - intMax

    How it's used: fill the gains + limits in a pidStruct_t (like gpioStruct_t), call
    pidReset once with the current measurement, then pidUpdate once every dt seconds.
    the gains can be changed between updates (live tuning), nothing else needs resetting

    Limitations:
        - fixed dt: the caller has to call pidUpdate at a steady rate (the main loop does)
        - D is taken on the measurement, not the error, so a setpoint step (button press)
          doesn't spike the output. while the setpoint is held it's the same as D on error
        - one set of limits shared by the integrator and the output
*/

#ifndef PID_H_
#define PID_H_

typedef struct {
    // gains, can be changed live
    float kp;               // %fan per mm of error
    float ki;               // %fan per (mm * s) of error
    float kd;               // %fan per (mm / s) of height change
    float tau;              // D-term low-pass time constant in seconds (0 = no filter)
    float dt;               // seconds between pidUpdate calls

    // limits
    float outMin, outMax;   // output clamp (fan duty 0 - 100 %)
    float intMin, intMax;   // integrator clamp (anti-windup)

    // state, managed by pid.c, read it for printing only
    float integrator;       // running I term, already multiplied by ki
    float differentiator;   // filtered D term
    float prevMeasurement;  // last measurement, for the D term
    float pTerm;            // last P term
    float out;              // last output
} pidStruct_t;

// clears the I and D state and sets the measurement the D term starts from,
// so the first update doesn't see a fake jump from 0
void pidReset(pidStruct_t *pid, float measurement);

// runs one step, returns the new output (already clamped to outMin - outMax)
float pidUpdate(pidStruct_t *pid, float setpoint, float measurement);

#endif /* PID_H_ */
