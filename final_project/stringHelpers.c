#include "stringHelpers.h"
#include <string.h> // strcmp, strlen
#include <stdlib.h> // strtoul
#include <ctype.h> // isalpha, isdigit

void parseFields(USER_DATA *data)
{
    bool validWord = false;
    uint8_t i;
    data->fieldCount = 0;

    for (i = 0; data->buffer[i] != '\0' && i < MAX_CHARS; i++)
    {
        // ctype functions need an unsigned char value
        unsigned char c = (unsigned char)data->buffer[i];

        // NOTE: this doesn't take account if the delimeter is a punctuation

        if (isalnum(c))
        {
            data->buffer[i] = (char)tolower(c); //converts entered commands to lowercase
            if (!validWord) // either start of string or after a delimeter -> next char transition
            {
                if (data->fieldCount == MAX_FIELDS) break; // ignore extra fields

                data->fieldPos[data->fieldCount]  = i;
                data->fieldType[data->fieldCount] = isalpha(c) ? 'a' : 'n'; // NOTE: doesn't cover all cases*
                                                                            // eg., 4x0 gets type 'n'
                data->fieldCount++;
                validWord = true;
            }
        }
        else
        {
            data->buffer[i] = '\0'; // delimiter terminates the field
            validWord = false;
        }
    }
}

char *getFieldString(USER_DATA *data, uint8_t fieldNumber)
{
    if (fieldNumber >= data->fieldCount)
        return NULL;
    return &data->buffer[data->fieldPos[fieldNumber]];
}

bool isCommand(USER_DATA *data, const char *strCommand, uint8_t minArguments)
{
    if (data->fieldCount < (uint8_t)(minArguments + 1))
        return false;  // command word + its arguments
    if (data->fieldType[0] != 'a')
        return false; // if the first word isn't a command that starts with a letter
    return strcmp(getFieldString(data, 0), strCommand) == 0; //returns true if the first word matches command
}

bool string2Uint(const char *str, uint32_t *num, uint32_t max)
{
    char *end;
    unsigned long val;

    // strtoul quietly accepts leading spaces, '+', and '-' (which wraps "-5"
    // to a huge value), so require the first char to be a digit
    if (str == NULL || !isdigit((unsigned char)str[0]))
        return false;

    val = strtoul(str, &end, 10);

    if (*end != '\0') // stopped early ie., a non-number outside the signs & space
        return false;
    if (val > max) // to catch overflow
        return false;

    *num = (uint32_t)val;
    return true;
}

void int2String(uint32_t num, char *buf)
{
    char tmp[11];
    uint8_t i = 0, j = 0;

    do {
        tmp[i++] = (char)('0' + (num % 10)); // digits come out reversed
        num /= 10;
    } while (num != 0);

    while (i > 0) {
        buf[j++] = tmp[--i]; // copy back in the right order
    }

    //null-terminate the string
    buf[j] = '\0';
}

void sint2String(int32_t num, char *buf)
{
    if (num < 0) {
        *buf++ = '-';
        // negate as unsigned so the most negative int32 doesn't overflow
        int2String((uint32_t)0 - (uint32_t)num, buf);
    }
    else int2String((uint32_t)num, buf);
}

void float2String(float num, char *buf, uint8_t decimals)
{
    uint32_t scale = 1, whole, frac;
    uint8_t i, len;

    if (decimals > 4) decimals = 4;
    for (i = 0; i < decimals; i++) scale *= 10;

    if (num < 0) {
        *buf++ = '-';
        num = -num;
    }

    // round once on the scaled value, then split it so 0.9996 -> "1.000", not "0.1000"
    uint32_t scaled = (uint32_t)(num * scale + 0.5f);
    whole = scaled / scale;
    frac  = scaled % scale;

    int2String(whole, buf);
    if (decimals == 0) return;

    len = (uint8_t)strlen(buf);
    buf[len++] = '.';

    // fractional digits right to left so leading zeros stay, e.g. .05
    for (i = decimals; i > 0; i--) {
        buf[len + i - 1] = (char)('0' + (frac % 10));
        frac /= 10;
    }
    buf[len + decimals] = '\0';
}
