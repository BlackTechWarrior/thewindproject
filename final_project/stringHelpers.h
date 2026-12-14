#ifndef STRING_HELPERS_H_
#define STRING_HELPERS_H_

#include <stdint.h>
#include <stdbool.h>

// extra buffer room for future commands; buffer is exactly 32 bytes
#define MAX_CHARS  31
#define MAX_FIELDS 4

typedef struct {
    char    buffer[MAX_CHARS + 1];
    uint8_t fieldCount;
    uint8_t fieldPos[MAX_FIELDS];   // index where each field starts
    char    fieldType[MAX_FIELDS];  // 'a' alpha, 'n' numeric
} USER_DATA;

// splits data->buffer into fields in place (delimiters become '\0')
void parseFields(USER_DATA *data);

// pointer to field n, or NULL if it doesn't exist
char *getFieldString(USER_DATA *data, uint8_t fieldNumber);

// true if field 0 equals strCommand and at least minArguments fields follow it
bool isCommand(USER_DATA *data, const char *strCommand, uint8_t minArguments);

// parses str as an unsigned decimal; true and writes *num only if
// str is non-empty, all digits, and <= max. *num unchanged on failure
bool string2Uint(const char *str, uint32_t *num, uint32_t max);

// writes num as decimal text into buf, null-terminated
// buf must hold at least 11 bytes (10 digits + '\0') for any uint32_t
void int2String(uint32_t num, char *buf);

// same as int2String but handles negatives, e.g. -12 -> "-12"
// buf must hold at least 12 bytes ('-' + 10 digits + '\0')
void sint2String(int32_t num, char *buf);

// writes num with a fixed number of decimals (rounded), e.g. (1.2345, 3) -> "1.235"
// decimals is capped at 4, buf must hold at least 17 bytes
void float2String(float num, char *buf, uint8_t decimals);

#endif /* STRING_HELPERS_H_ */