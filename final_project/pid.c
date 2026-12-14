/* PID controller with integrator clamping (anti-windup) and a low-pass filtered D term */

#include <stdbool.h>
#include "pid.h"

// keeps x inside lo - hi
static float clamp(float x, float lo, float hi) {
    if (x < lo) return lo;
    if (x > hi) return hi;
    return x;
}

void pidReset(pidStruct_t *pid, float measurement) {
    pid->integrator = 0;
    pid->differentiator = 0;
    pid->prevMeasurement = measurement;
    pid->pTerm = 0;
    pid->out = 0;
}

float pidUpdate(pidStruct_t *pid, float setpoint, float measurement) {

    float error = setpoint - measurement; // + = plunger below target -> needs more fan

    // P: proportional to how far off we are right now
    pid->pTerm = pid->kp * error;

    // I: accumulate ki * error * dt. ki is multiplied in here (not at the output)
    // so changing ki live only changes how fast it builds, the output doesn't jump
    float iStep = pid->ki * error * pid->dt;

    // anti-windup part 1: if the output was already pinned at a limit last update and
    // this step would push it further into that limit, don't integrate. the fan can't
    // go past 0 or 100 %, so growing I there only means a big overshoot later
    bool pinnedHigh = (pid->out >= pid->outMax) && (iStep > 0);
    bool pinnedLow  = (pid->out <= pid->outMin) && (iStep < 0);
    if (!pinnedHigh && !pinnedLow) pid->integrator += iStep;

    // anti-windup part 2: hard clamp on the integrator itself. the limits are the
    // output range since I alone has to find the hover duty (no hard-coded fan force)
    pid->integrator = clamp(pid->integrator, pid->intMin, pid->intMax);

    // D: low-pass filtered derivative, Kd * s / (tau * s + 1), backward Euler:
    //   D[n] = (tau * D[n-1] + Kd * (e[n] - e[n-1])) / (tau + dt)
    // tau = 0 gives plain Kd * de/dt, bigger tau smooths the sensor noise more.
    // with the setpoint held, e[n] - e[n-1] = -(m[n] - m[n-1]), so the measurement is
    // used instead: same thing, but a button press doesn't kick the output
    pid->differentiator = (pid->tau * pid->differentiator
                           - pid->kd * (measurement - pid->prevMeasurement))
                          / (pid->tau + pid->dt);
    pid->prevMeasurement = measurement;

    // sum it up and keep it in the range the fan can actually do
    pid->out = clamp(pid->pTerm + pid->integrator + pid->differentiator,
                     pid->outMin, pid->outMax);

    return pid->out;
}
