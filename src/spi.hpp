#pragma once

#include <stdint.h>

extern "C" {
#include "ch32v003fun.h"
}

class SoftSPI {
public:
    // Конфигурация SCK (пример: PA1)
    static constexpr uint32_t SCK_PORT_BASE  = GPIOA_BASE;
    static constexpr uint32_t SCK_RCC_MASK   = RCC_APB2Periph_GPIOA;
    static constexpr uint8_t  SCK_PIN        = 1;

    // Конфигурация MOSI (пример: PA2)
    static constexpr uint32_t MOSI_PORT_BASE = GPIOA_BASE;
    static constexpr uint32_t MOSI_RCC_MASK  = RCC_APB2Periph_GPIOA;
    static constexpr uint8_t  MOSI_PIN       = 2;

    // Конфигурация MISO (пример: PD6; укажите 0xFF, если MISO не используется)
    static constexpr uint32_t MISO_PORT_BASE = GPIOD_BASE;
    static constexpr uint32_t MISO_RCC_MASK  = RCC_APB2Periph_GPIOD;
    static constexpr uint8_t  MISO_PIN       = 6;

    // Конфигурация CS (укажите 0xFF, если CS притянут к земле или управляется снаружи)
    static constexpr uint32_t CS_PORT_BASE   = GPIOD_BASE;
    static constexpr uint32_t CS_RCC_MASK    = RCC_APB2Periph_GPIOD;
    static constexpr uint8_t  CS_PIN         = 0xFF;

    // Задержка полупериода такта (0 = максимальная скорость, ~1-2 МГц)
    static constexpr uint16_t DELAY_US       = 0;

    static void init() {
        RCC->APB2PCENR |= (SCK_RCC_MASK | MOSI_RCC_MASK);

        // SCK: Output Push-Pull, 30 МГц (0b0011 = 0x3), исходно 0 (Mode 0)
        sckLow();
        sckPort()->CFGLR &= ~(0xFUL << (SCK_PIN * 4));
        sckPort()->CFGLR |=  (0x3UL << (SCK_PIN * 4));

        // MOSI: Output Push-Pull, 30 МГц (0x3), исходно 0
        mosiLow();
        mosiPort()->CFGLR &= ~(0xFUL << (MOSI_PIN * 4));
        mosiPort()->CFGLR |=  (0x3UL << (MOSI_PIN * 4));

        // MISO: Floating Input (0b0100 = 0x4)
        if constexpr (MISO_PIN != 0xFF) {
            RCC->APB2PCENR |= MISO_RCC_MASK;
            misoPort()->CFGLR &= ~(0xFUL << (MISO_PIN * 4));
            misoPort()->CFGLR |=  (0x4UL << (MISO_PIN * 4));
        }

        // CS: Output Push-Pull, 30 МГц (0x3), исходно 1 (неактивен)
        if constexpr (CS_PIN != 0xFF) {
            RCC->APB2PCENR |= CS_RCC_MASK;
            csHigh();
            csPort()->CFGLR &= ~(0xFUL << (CS_PIN * 4));
            csPort()->CFGLR |=  (0x3UL << (CS_PIN * 4));
        }
    }

    static inline void select() {
        if constexpr (CS_PIN != 0xFF) {
            csLow();
            delay();
        }
    }

    static inline void deselect() {
        if constexpr (CS_PIN != 0xFF) {
            delay();
            csHigh();
        }
    }

    // Одновременная отправка и приём 1 байта (MSB first, SPI Mode 0)
    static uint8_t transferByte(uint8_t txData) {
        uint8_t rxData = 0;

        for (uint8_t i = 0; i < 8; ++i) {
            // 1. Выставляем бит на MOSI при низком SCK
            if (txData & 0x80) {
                mosiHigh();
            } else {
                mosiLow();
            }
            txData <<= 1;
            delay();

            // 2. Нарастающий фронт SCK -> ведомый читает MOSI, мы читаем MISO
            sckHigh();
            rxData <<= 1;
            if constexpr (MISO_PIN != 0xFF) {
                if (misoRead()) {
                    rxData |= 1;
                }
            }
            delay();

            // 3. Спад SCK
            sckLow();
        }

        return rxData;
    }

    // Пакетный обмен (любой из буферов может быть nullptr)
    static void transfer(const uint8_t* txBuf, uint8_t* rxBuf, uint16_t len) {
        for (uint16_t i = 0; i < len; ++i) {
            uint8_t tx = txBuf ? txBuf[i] : 0xFF;
            uint8_t rx = transferByte(tx);
            if (rxBuf) {
                rxBuf[i] = rx;
            }
        }
    }

private:
    static inline GPIO_TypeDef* sckPort()  { return reinterpret_cast<GPIO_TypeDef*>(SCK_PORT_BASE); }
    static inline GPIO_TypeDef* mosiPort() { return reinterpret_cast<GPIO_TypeDef*>(MOSI_PORT_BASE); }
    static inline GPIO_TypeDef* misoPort() { return reinterpret_cast<GPIO_TypeDef*>(MISO_PORT_BASE); }
    static inline GPIO_TypeDef* csPort()   { return reinterpret_cast<GPIO_TypeDef*>(CS_PORT_BASE); }

    static inline void delay() {
        if constexpr (DELAY_US > 0) {
            Delay_Us(DELAY_US);
        }
    }

    static inline void sckLow()   { sckPort()->BSHR  = (1UL << (SCK_PIN + 16)); }
    static inline void sckHigh()  { sckPort()->BSHR  = (1UL << SCK_PIN); }

    static inline void mosiLow()  { mosiPort()->BSHR = (1UL << (MOSI_PIN + 16)); }
    static inline void mosiHigh() { mosiPort()->BSHR = (1UL << MOSI_PIN); }

    static inline bool misoRead() { return (misoPort()->INDR >> MISO_PIN) & 1; }

    static inline void csLow()    { csPort()->BSHR   = (1UL << (CS_PIN + 16)); }
    static inline void csHigh()   { csPort()->BSHR   = (1UL << CS_PIN); }
};