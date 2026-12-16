#pragma once

#include <stdint.h>
#include "ch32fun.h"


class SoftI2C {
public:
    // Конфигурация пинов (пример для PC1 и PC2)
    static constexpr uint32_t PORT_BASE = GPIOA_BASE; //Порт "A"
    static constexpr uint32_t RCC_MASK  = RCC_APB2Periph_GPIOA;
    static constexpr uint8_t  SDA_PIN   = 1; //пин 1 порта "A"
    static constexpr uint8_t  SCL_PIN   = 2; //пин 2 порта "A"

    static inline volatile uint16_t DELAY_US  = 5; // ~100 кГц???

    enum class I2CSpeed : uint8_t {
        Standard_100kHz,
        Fast_400kHz
    };

    

    static void init(I2CSpeed speed = SoftI2C::I2CSpeed::Standard_100kHz) {
        RCC->APB2PCENR |= RCC_MASK;

        DELAY_US = (speed == I2CSpeed::Fast_400kHz) ? 1 : 5;


        // Отпускаем линии до настройки режима, чтобы не было ложного спада
        sdaHigh();
        sclHigh();

        // Режим Output Open-Drain, 10 МГц (0b0101 = 0x5)
        port()->CFGLR &= ~((0xFUL << (SDA_PIN * 4)) | (0xFUL << (SCL_PIN * 4)));
        port()->CFGLR |=  ((0x5UL << (SDA_PIN * 4)) | (0x5UL << (SCL_PIN * 4)));
    }

    static void start() {
        sdaHigh();
        sclHighWait();
        sdaLow();
        delay();
        sclLow();
        delay();
    }

    static void stop() {
        sdaLow();
        delay();
        sclHighWait();
        sdaHigh();
        delay();
    }

    // Возвращает true при получении ACK, false при NACK
    static bool writeByte(uint8_t data) {
        for (uint8_t i = 0; i < 8; ++i) {
            if (data & 0x80) {
                sdaHigh();
            } else {
                sdaLow();
            }
            data <<= 1;
            delay();
            sclHighWait();
            sclLow();
        }

        // 9-й такт: чтение ACK/NACK
        sdaHigh();
        delay();
        sclHighWait();
        bool ack = !sdaRead(); // 0 на линии означает ACK
        sclLow();
        delay();

        return ack;
    }

    // ack = true -> шлём ACK (читаем дальше)
    // ack = false -> шлём NACK (последний байт)
    static uint8_t readByte(bool ack) {
        uint8_t data = 0;
        sdaHigh();

        for (uint8_t i = 0; i < 8; ++i) {
            data <<= 1;
            delay();
            sclHighWait();
            if (sdaRead()) {
                data |= 1;
            }
            sclLow();
        }

        // 9-й такт: отправка ACK или NACK
        if (ack) {
            sdaLow();
        } else {
            sdaHigh();
        }
        delay();
        sclHighWait();
        sclLow();
        sdaHigh();
        delay();

        return data;
    }

    // Универсальный обмен: запись txBuf (если есть) и чтение rxBuf (если есть)
    static bool transfer(uint8_t addr7bit, const uint8_t* txBuf, uint8_t txLen, uint8_t* rxBuf, uint8_t rxLen) {
        if (txLen == 0 && rxLen == 0) return false;

        if (txLen > 0) {
            start();
            if (!writeByte((addr7bit << 1) | 0)) {
                stop();
                return false;
            }
            for (uint8_t i = 0; i < txLen; ++i) {
                if (!writeByte(txBuf[i])) {
                    stop();
                    return false;
                }
            }
        }

        if (rxLen > 0) {
            start(); // Start или Repeated Start
            if (!writeByte((addr7bit << 1) | 1)) {
                stop();
                return false;
            }
            for (uint8_t i = 0; i < rxLen; ++i) {
                bool sendAck = (i < (rxLen - 1));
                rxBuf[i] = readByte(sendAck);
            }
        }

        stop();
        return true;
    }

    // Проверка наличия устройства на шине (для сканера адресов)
    static bool ping(uint8_t addr7bit) {
        start();
        bool ack = writeByte((addr7bit << 1) | 0);
        stop();
        return ack;
    }

private:
    static inline GPIO_TypeDef* port() {
        return reinterpret_cast<GPIO_TypeDef*>(PORT_BASE);
    }

    static inline void delay() {
        Delay_Us(DELAY_US);
    }

    static inline void sdaLow()  { port()->BSHR = (1UL << (SDA_PIN + 16)); }
    static inline void sdaHigh() { port()->BSHR = (1UL << SDA_PIN); }
    static inline bool sdaRead() { return (port()->INDR >> SDA_PIN) & 1; }

    static inline void sclLow()  { port()->BSHR = (1UL << (SCL_PIN + 16)); }
    static inline void sclHigh() { port()->BSHR = (1UL << SCL_PIN); }
    static inline bool sclRead() { return (port()->INDR >> SCL_PIN) & 1; }

    static inline void sclHighWait() {
        sclHigh();
        delay();
        uint16_t timeout = 1000;
        while (!sclRead() && --timeout) {
            Delay_Us(1);
        }
    }
};