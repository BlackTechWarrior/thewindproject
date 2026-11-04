
#ifndef STRING_HELPERS_H_
#define STRING_HELPERS_H_

#include <stdint.h>

//using do... whiles as they run at least once to handle the 0's case

static inline uint8_t numDigits(uint32_t num) {
    
    uint8_t count = 0; 

    do {
        num /= 10;
        count++;
    } while (num != 0);
    return count;
}

static inline void int2String (uint32_t num, char* buf) {
    
    //add a string terminator at the end of the string ie., array[size]
    //this is because the size of the string is the num. of the digits
    uint8_t i = numDigits(num);
    buf[i] = '\0';

    do {
        i--;
        buf[i] = (num % 10) + '0'; //converting the digit to it's equivalent ascii char
        num /= 10;     
    } while (num != 0);
}

#endif /* STRING_HELPERS_H_ */
