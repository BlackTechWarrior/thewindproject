

#include "gpio.h"
#include "tm4c123gh6pm.h"

#define PORTE_MASK  (uint32_t)(1 << 4)
#define PORTE_BASE  (uint32_t)0x40024000

void gpioWrite(uint8_t pin_mask, uint8_t value) {
    if (!(pin_mask == TRIG_MASK || pin_mask == ECHO_MASK)) return;
    else *(volatile uint32_t *)(PORTE_BASE + (pin_mask << 2)) = value;
}

uint8_t gpioRead(uint8_t pin_mask) {
    return *(volatile uint32_t *)(PORTE_BASE + (pin_mask << 2));
}

void initGpio(void) {

    //enable clock to GPIO Port E
    SYSCTL_RCGCGPIO_R |= PORTE_MASK;

    //delay to give peripheral time to wake up 
    __delay_cycles(3); 

    //config direction
    //TRIG == output (1) consider the TM4C is outputting to the sensor to ping it 
    //ECHO == input (0) considering the TM4C reads a signal from the sensor
    GPIO_PORTE_DIR_R |= TRIG_MASK;
    GPIO_PORTE_DIR_R &= ~ECHO_MASK;

    //digital enable both pins
    GPIO_PORTE_DEN_R |= (ECHO_MASK | TRIG_MASK);

    //setup interrupt for the echo pin 
    GPIO_PORTE_IM_R &= ~ECHO_MASK;  //mask during config
    GPIO_PORTE_IS_R &= ~ECHO_MASK;  //disable IS
    GPIO_PORTE_IBE_R |= ECHO_MASK;  //enable interrupt for both edges
    GPIO_PORTE_ICR_R = ECHO_MASK;   //clear any pending interrupts (if any)
    GPIO_PORTE_IM_R |= ECHO_MASK;   //enable back

    //explicitly set TRIG PIN to 0
    gpioWrite(TRIG_MASK, 0);
}

void nvicEchoPinEnable (void) {
    NVIC_EN0_R =  (1 << (INT_GPIOE - 16));
}