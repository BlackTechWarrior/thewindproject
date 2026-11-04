#ifndef GPIO_H_
#define GPIO_H_

#include <stdint.h>


#define TRIG_MASK   (uint8_t)(1 << 0) //PE0
#define ECHO_MASK   (uint8_t)(1 << 1) //PE1

//func declarations
void initGpio(void); 
void gpioWrite(uint8_t p, uint8_t v);
uint8_t gpioRead(uint8_t p);
void nvicEchoPinEnable (void);

#endif /* GPIO_H_ */