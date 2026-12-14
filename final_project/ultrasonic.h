/* RCWL-1601 ultrasonic driver, echo timed by the WTIMER0 free-running counter on both edges */

#ifndef ULTRASONIC_H_
#define ULTRASONIC_H_

#include <stdint.h>
#include <stdbool.h>

void initUltrasonicSensor(void); // setups the echo and the trig pins
bool mmAvgMeasuredDistance (uint32_t *mmDist, uint8_t samples); // averages the samples that finish into *mmDist; returns false if none did
bool mmMeasuredDistance (uint32_t *mmDist, uint32_t timeoutUs); // one reading that waits at most timeoutUs for the echo; returns false on timeout
#endif /* ULTRASONIC_H_ */
