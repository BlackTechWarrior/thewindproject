/*
    Extremely lean GPIO driver (TM4C123GH6PM)

    Some limitations include:
        - pull-ups only (no pull-downs, drive strength, etc.) during init, and registers can't be
          edited at runtime (do it directly if needed)
        - APB GPIO only (no AHB)
        - locked pins (PF0, PD7) get unlocked automatically, the JTAG pins (PC0-PC3) are never touched
        - can't configure pins that use AFSEL (e.g. PF1 for PWM): let that peripheral's init own them
        - interrupts have no priority setting (all default to 0)
        - one ISR per port: the GPIOx_Handler functions below must be placed in the
          startup file's vector table, and no other handler may be used for that port
        - level-triggered interrupts can't be cleared by ICR: the callback must remove
          the condition, or the ISR keeps re-entering
        - shotgun code: only basic checks are done, so correct usage is on the caller.
          use defined names to aid with correctness, e.g. #define LED_PIN  PIN1

    However, strategy is that it should be easily scalable & hardened as need arises
*/

#ifndef GPIO_H_
#define GPIO_H_

#include <stdint.h>

// ports
#define PORTA 0
#define PORTB 1
#define PORTC 2
#define PORTD 3
#define PORTE 4
#define PORTF 5
#define PORTCOUNT 6  // out-of-bounds check for ports

// pin MASKS (bit positions), combine with |
#define PIN0 (1u << 0)
#define PIN1 (1u << 1)
#define PIN2 (1u << 2)
#define PIN3 (1u << 3)
#define PIN4 (1u << 4)
#define PIN5 (1u << 5)
#define PIN6 (1u << 6)
#define PIN7 (1u << 7)
#define PINCOUNT 8   // number of pins per port

/*
    RANDOM NOTES:
     interrupts on gpio:
     - IS : set = detect levels, clear = detect edges
     - IBE: set (with IS clear) = interrupt on both edges, IEV ignored
     - IEV: set = rising edge / high level, clear = falling edge / low level
     - IM : set = pin sends its interrupt to the interrupt controller
     - RIS: set = interrupt occurred on that pin. edge: write 1 to ICR to clear,
            level: the level must be deasserted
     - MIS: RIS & IM, i.e. the pins that actually interrupted
*/

// callback for interrupt pins, receives the mask of the pin that fired (e.g. PIN2)
typedef void (*gpioIntCallback_t)(uint8_t pin);

typedef struct {
    uint8_t port;           // PORTA thru PORTF
    uint8_t pins;           // every pin this config manages (mask)
    uint8_t output_pins;    // subset of pins that are outputs, the rest are inputs
    uint8_t digital_pins;   // subset of pins to digitally enable (DEN)
    uint8_t pullup_pins;    // subset of pins with the internal pull-up on (buttons to ground)

    // interrupt type per pin, each a subset of pins, put a pin in at most one
    uint8_t inten_fe_pins;  // falling edge
    uint8_t inten_re_pins;  // rising edge
    uint8_t inten_be_pins;  // both edges
    uint8_t inten_ll_pins;  // low level
    uint8_t inten_hl_pins;  // high level
} gpioStruct_t;

// func declarations
// ------------------------------------------------------------------------------------

// initialize the pins described by a config, enables the port's NVIC IRQ if any
// interrupt pins are set
void initGpio(const gpioStruct_t *cfg);

// write one or more pins atomically, value is a bit pattern in the pins' positions
// e.g. gpioWrite(PORTD, PIN2 | PIN3, PIN2) -> PD2 high, PD3 low
void gpioWrite(uint8_t port, uint8_t pins, uint8_t value);

// toggle one or more pins
void gpioToggle(uint8_t port, uint8_t pins);

// read one or more pins atomically, returns their bits in position
// (single pin: nonzero = high)
uint8_t gpioRead(uint8_t port, uint8_t pins);

// register a callback for one or more pins, call BEFORE gpioInit for that port
void gpioRegisterCallback(uint8_t port, uint8_t pins, gpioIntCallback_t ISRfunc);

// ISR entry points
void GPIOA_Handler(void);
void GPIOB_Handler(void);
void GPIOC_Handler(void);
void GPIOD_Handler(void);
void GPIOE_Handler(void);
void GPIOF_Handler(void);

#endif /* GPIO_H_ */