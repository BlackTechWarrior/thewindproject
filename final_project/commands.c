// live PID tuning from the keyboard + the UART status prints

#include "commands.h"
#include "stringHelpers.h"
#include "uart0.h"

/*
 * KEY LIST (lowercase = fine step, uppercase = 10x step)
 * q / a ; Kp up / down
 * w / s ; Ki up / down
 * e / d ; Kd up / down
 * r / f ; tau up / down
 * p     ; print the gains
 * ?     ; print this list
 *
 * single keys instead of lab6's typed commands: getsUart0 waits for enter,
 * which would freeze the control loop (and drop the plunger) while typing
 */

#define KP_STEP     0.01f
#define KI_STEP     0.01f
#define KD_STEP     0.01f
#define TAU_STEP    0.005f // s
#define COARSE      10     // uppercase multiplier

static char buf[17]; // fits any float2String / sint2String result

// print functions
static void printFloat(char *label, float value, uint8_t decimals) {
    putsUart0(label);
    float2String(value, buf, decimals);
    putsUart0(buf);
}

static void printInt(char *label, int32_t value) {
    putsUart0(label);
    sint2String(value, buf);
    putsUart0(buf);
}

// adds step to *value, never below 0 (negative gains would push the wrong way)
static void adjust(float *value, float step) {
    *value += step;
    if (*value < 0) *value = 0;
}

// public functions

void printHelp(void) {
    putsUart0("keys: q/a Kp  w/s Ki  e/d Kd  r/f tau  (+/-, CAPS = 10x step)\r\n");
    putsUart0("      p gains  ? help   |  SW1 target up 10 mm, SW2 target down 10 mm\r\n");
}

void printGains(const pidStruct_t *pid) {
    printFloat("Kp: ", pid->kp, 3);
    printFloat("  Ki: ", pid->ki, 3);
    printFloat("  Kd: ", pid->kd, 3);
    printFloat("  tau: ", pid->tau, 3);
    putsUart0(" s\r\n");
}

void printStatus(int32_t height, int32_t target, const pidStruct_t *pid) {
    printInt("h: ", height);
    printInt(" mm  t: ", target);
    printInt(" mm  e: ", target - height);
    printFloat(" mm  fan: ", pid->out, 1);
    printFloat(" %  |  Kp ", pid->kp, 3);
    printFloat(" Ki ", pid->ki, 3);
    printFloat(" Kd ", pid->kd, 3);
    printFloat(" tau ", pid->tau, 3);
    putsUart0("\r\n");
}

bool processKey(char c, pidStruct_t *pid) {

    // uppercase -> coarse step, then fold to lowercase so one switch handles both
    float scale = 1;
    if (c >= 'A' && c <= 'Z') {
        scale = COARSE;
        c = (char)(c - 'A' + 'a');
    }

    switch (c) {
        case 'q': adjust(&pid->kp,  KP_STEP * scale);  break;
        case 'a': adjust(&pid->kp, -KP_STEP * scale);  break;
        case 'w': adjust(&pid->ki,  KI_STEP * scale);  break;
        case 's': adjust(&pid->ki, -KI_STEP * scale);  break;
        case 'e': adjust(&pid->kd,  KD_STEP * scale);  break;
        case 'd': adjust(&pid->kd, -KD_STEP * scale);  break;
        case 'r': adjust(&pid->tau,  TAU_STEP * scale); break;
        case 'f': adjust(&pid->tau, -TAU_STEP * scale); break;

        case 'p': printGains(pid); return false;
        case '?': printHelp();     return false;

        // sink for other keys (enter, typos, etc.)
        default: return false;
    }

    printGains(pid);
    return true;
}
