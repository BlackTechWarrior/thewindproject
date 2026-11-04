
/* for the functions that main couldn't contain? */

#ifndef ULTRASONIC_H_
#define ULTRASONIC_H_

#include <stdint.h>
#include <stdbool.h>

void initUltrasonicSensor(void); // setups the echo and the trig pins
bool mmAvgMeasuredDistance (uint32_t *mmDist, uint8_t samples); // averages the samples that finish into *mmDist; returns false if none did
#endif /* ULTRASONIC_H_ */