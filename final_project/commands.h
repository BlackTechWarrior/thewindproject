// live PID tuning from the keyboard + the UART status prints

#ifndef COMMANDS_H_
#define COMMANDS_H_

#include <stdint.h>
#include <stdbool.h>
#include "pid.h"

// handles one key from the terminal, returns true if a gain changed.
// prints the gains after every change (project requirement)
bool processKey(char c, pidStruct_t *pid);

void printHelp(void);
void printGains(const pidStruct_t *pid);

// one status line: height, target, error, fan duty and the gains
void printStatus(int32_t height, int32_t target, const pidStruct_t *pid);

#endif /* COMMANDS_H_ */
