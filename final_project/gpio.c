// includes & defines
//-----------------------------------------------------------------------
#include "gpio.h"
#include "tm4c123gh6pm.h"

#define VALID_SUBSET(set, sub)  (((~(set)) & (sub)) == 0)
#define GPIO_REG(base, offset)  (*(volatile uint32_t *)((uint32_t)(base) + (offset)))

// byte offsets from the port base, DS GPIO register map
#define DIR_OFFSET  0x400
#define IS_OFFSET   0x404
#define IBE_OFFSET  0x408
#define IEV_OFFSET  0x40C
#define IM_OFFSET   0x410
#define MIS_OFFSET  0x418
#define ICR_OFFSET  0x41C
#define PUR_OFFSET  0x510
#define DEN_OFFSET  0x51C
#define LOCK_OFFSET 0x520
#define CR_OFFSET   0x524

// file-scoped data
// ----------------------------------------------------------------------

// port base addresses, converted to numbers to be able to do byte arithmetic
static const uint32_t PORTBASES[PORTCOUNT] = {
    (uint32_t)GPIO_PORTA_DATA_BITS_R,
    (uint32_t)GPIO_PORTB_DATA_BITS_R,
    (uint32_t)GPIO_PORTC_DATA_BITS_R,
    (uint32_t)GPIO_PORTD_DATA_BITS_R,
    (uint32_t)GPIO_PORTE_DATA_BITS_R,
    (uint32_t)GPIO_PORTF_DATA_BITS_R
};

// IRQ number (INT number - 16) for each port, Table 2-9 pg. 104 in DS
static const uint8_t PORTINTNUM[PORTCOUNT] = {
    0, 1, 2, 3, 4, 30
};

// pins that come out of reset locked (commit register cleared), see GPIOLOCK/GPIOCR in the DS
// PC0-PC3 are JTAG and also locked, but left out on purpose so they never get unlocked
static const uint8_t LOCKEDPINS[PORTCOUNT] = {
    0, 0, 0, PIN7, 0, PIN0
};

// registered interrupt callbacks, [port][pin index], NULL = none
static gpioIntCallback_t callbacks[PORTCOUNT][PINCOUNT];

// file-scoped functions
// ----------------------------------------------------------------------

// clears the managed pins in a register, then sets the wanted ones.
// pins outside 'managed' are left untouched
static void regApply(uint32_t base, uint32_t offset, uint8_t managed, uint8_t wanted)
{
    GPIO_REG(base, offset) = (GPIO_REG(base, offset) & ~(uint32_t)managed) | wanted;
}

// shared body of every port ISR: find which pins fired, clear them, run their callbacks
static void gpioDispatch(uint8_t port)
{
    uint32_t base  = PORTBASES[port];
    uint8_t  fired = (uint8_t)GPIO_REG(base, MIS_OFFSET);

    GPIO_REG(base, ICR_OFFSET) = fired; // clear first

    uint8_t pin;
    for (pin = 0; pin < PINCOUNT; pin++) {
        uint8_t mask = (uint8_t)(1u << pin);
        if ((fired & mask) && callbacks[port][pin])
            callbacks[port][pin](mask);
    }
}

// function definitions
// ----------------------------------------------------------------------------
void initGpio(const gpioStruct_t *cfg)
{
    if (cfg->port >= PORTCOUNT) return;

    uint8_t intAll = cfg->inten_fe_pins | cfg->inten_re_pins | cfg->inten_be_pins
                   | cfg->inten_ll_pins | cfg->inten_hl_pins;

    // checks (not complete)
    if (!VALID_SUBSET(cfg->pins, cfg->output_pins)) return;
    if (!VALID_SUBSET(cfg->pins, cfg->digital_pins)) return;
    if (!VALID_SUBSET(cfg->pins, cfg->pullup_pins)) return;
    if (!VALID_SUBSET(cfg->pins, intAll)) return;

    uint32_t base = PORTBASES[cfg->port];

    // enable the related clock to the port and wait until it's ready
    SYSCTL_RCGCGPIO_R |= (1u << cfg->port);
    __delay_cycles(3);

    // unlock any locked pins in this config (e.g. PF0 for SW2), otherwise the
    // writes to DIR, PUR and DEN below are ignored for them
    uint8_t locked = cfg->pins & LOCKEDPINS[cfg->port];
    if (locked) {
        GPIO_REG(base, LOCK_OFFSET) = GPIO_LOCK_KEY;
        GPIO_REG(base, CR_OFFSET) |= locked;
        GPIO_REG(base, LOCK_OFFSET) = 0; // lock it back, CR keeps the commit
    }

    // keep the managed pins from interrupting while we configure
    regApply(base, IM_OFFSET, cfg->pins, 0);

    // direction: outputs set, the rest of the managed pins become inputs
    regApply(base, DIR_OFFSET, cfg->pins, cfg->output_pins);

    // pull-ups, so buttons wired to ground read 1 when released and 0 when pressed
    regApply(base, PUR_OFFSET, cfg->pins, cfg->pullup_pins);

    //------------
    // any extra configs to be implemented go here
    // eg., pull-downs, current drive strength
    //------------

    // digital enable, last so pins go live once everything else is set
    regApply(base, DEN_OFFSET, cfg->pins, cfg->digital_pins);

    // interrupts (if any)
    if (intAll == 0) return;

    regApply(base, IS_OFFSET,  cfg->pins, cfg->inten_ll_pins | cfg->inten_hl_pins); // level enable
    regApply(base, IBE_OFFSET, cfg->pins, cfg->inten_be_pins); // both edges
    regApply(base, IEV_OFFSET, cfg->pins, cfg->inten_re_pins | cfg->inten_hl_pins); // rising/high

    GPIO_REG(base, ICR_OFFSET) = cfg->pins; // wipe flags set during config
    regApply(base, IM_OFFSET, cfg->pins, intAll); // unmask the interrupt pins

    NVIC_EN0_R = (1u << PORTINTNUM[cfg->port]); // write-1-to-enable
}

void gpioWrite(uint8_t port, uint8_t pins, uint8_t value)
{
    if (port >= PORTCOUNT) return;
    GPIO_REG(PORTBASES[port], (uint32_t)pins << 2) = value; // address-masked write
}

void gpioToggle(uint8_t port, uint8_t pins)
{
    if (port >= PORTCOUNT) return;
    GPIO_REG(PORTBASES[port], (uint32_t)pins << 2) ^= pins; // only the masked pins change
}

uint8_t gpioRead(uint8_t port, uint8_t pins)
{
    if (port >= PORTCOUNT) return 0;
    return (uint8_t)GPIO_REG(PORTBASES[port], (uint32_t)pins << 2);
}

void gpioRegisterCallback(uint8_t port, uint8_t pins, gpioIntCallback_t ISRfunc)
{
    if (port >= PORTCOUNT) return;

    uint8_t pin;
    for (pin = 0; pin < PINCOUNT; pin++)
        if (pins & (1u << pin))
            callbacks[port][pin] = ISRfunc;
}

// ISR entry points, referenced from the startup file's vector table
void GPIOA_Handler(void) { gpioDispatch(PORTA); }
void GPIOB_Handler(void) { gpioDispatch(PORTB); }
void GPIOC_Handler(void) { gpioDispatch(PORTC); }
void GPIOD_Handler(void) { gpioDispatch(PORTD); }
void GPIOE_Handler(void) { gpioDispatch(PORTE); }
void GPIOF_Handler(void) { gpioDispatch(PORTF); }