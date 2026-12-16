#include "ch32fun.h"
#include <stdint.h>
#include "ch32v003hw.h"
#include "i2c.hpp"


extern "C" {
    #include "rv003usb.h"
}

//ВНИМАНИЕ: распиновка портов ввода вывода в разных файлах
// usb_config.h PORT C 1,2,4 пины
// i2c.hpp порт A, 1,2
//
//


void initPins(){
    funPinMode(PA2, GPIO_Speed_10MHz | GPIO_CNF_OUT_PP);
    funPinMode(PD6, GPIO_Speed_10MHz | GPIO_CNF_OUT_PP);

    funDigitalWrite(PA2, FUN_HIGH);
    funDigitalWrite(PD6, FUN_HIGH);

}

#define USB_PACKET_SIZE 8
#define USB_TRANSFER_TIMEOUT_MS USB_POLL_INTERVAL*8 //50 ms - смотри в config_descriptor usb_config.h если там изменить время опроса, usb то и это время нужно менять!





class USB_I2C_Bridge{
    #pragma pack(push, 1)

    enum class USB_Result : uint8_t {
        UNKNOWN =   0,
        SUCCESS =   0b10000000,
        FAIL =      0b01000000,
    };

    enum class USB_ResultError: uint8_t{
        NO_ERROR = 0,
        
        RECIEVE_FAIL = 1,
        RECIEVE_BUSY = 2,

        WRONG_RESULT_PARAMS = 3,
        WRONG_RESULT_PAYLOAD_SIZE = 4,

        WRONG_QUERY_COMMAND = 5,
        WRONG_QUERY_PAYLOAD_SIZE = 6,


        I2C_WRONG_ADDRESS = 100,
        I2C_READ_BUFFER_TOO_BIG = 101,
        I2C_WRITE_BUFFER_TOO_BIG = 102,
        I2C_COMMUNICATION_ERROR = 103,



    };

    enum class USB_Command: uint8_t {
        ECHO = 1,
        I2C_PING = 2,
        I2C_TRANSMIT =3,
        DEBUG_GPIO = 4,
    };

    struct alignas(4) USB_QueryHeader {
        USB_Command command;         // смещение 0 (1 байт)  — 0xA5
        uint8_t payloadSize;       // смещение 1 (1 байт)  — количество идущих дальше пакетов за заголовком
        uint8_t i2cAddr;
        uint8_t i2cWrite;
        uint8_t i2cBytesToRead;
        uint8_t reserved[USB_PACKET_SIZE-5];
    };

    struct alignas(4) USB_ResultHeader {
        USB_Result result;         // смещение 0 (1 байт)  — 0xA5
        USB_ResultError error;
        uint8_t payloadSize;       // смещение 1 (1 байт)  — количество идущих дальше пакетов за заголовком
        uint8_t reserved[USB_PACKET_SIZE-3];
    };

    #pragma pack(pop)


    static_assert(sizeof(USB_QueryHeader) == USB_PACKET_SIZE, "USB_Query must be exactly USB_PACKET_SIZE bytes!");
    static_assert(sizeof(USB_ResultHeader) == USB_PACKET_SIZE, "USB_Result must be exactly USB_PACKET_SIZE bytes!");

    

    private:
        alignas(4) inline static uint8_t _tx_buf[8] = {0};
        inline static volatile uint8_t _tx_have_data = false;
        inline static volatile uint8_t _tx_transmit_complete = false;

        alignas(4) inline static uint8_t _rx_buf[8] = {0};
        inline static volatile uint8_t _rx_have_data = false;


        static uint32_t getTickMs() {
            static uint32_t last_cnt = 0;
            static uint32_t ms = 0;

            uint32_t now = SysTick->CNT;
            uint32_t diff = now - last_cnt;

            if (diff >= DELAY_MS_TIME) {
                uint32_t elapsed_ms = diff / DELAY_MS_TIME;
                ms += elapsed_ms;
                last_cnt += elapsed_ms * DELAY_MS_TIME;
            }

            return ms;
        }

        /*Блокирующая функция записи данных в usb (ВНИМАНИЕ, смотри время опроса по USB, таймаут может )*/
        static bool usb_write_raw_packet(const uint8_t* packet, uint8_t packet_size, uint32_t timeout_ms = USB_TRANSFER_TIMEOUT_MS){
            if (!packet || packet_size == 0) return false;

            for(uint16_t i=0; i<packet_size; i+=8){
                //ожидаем освобождения буффера для передачи
                uint32_t start = getTickMs(); // или (SysTick->CNT) в ch32v003fun
                while (_tx_have_data) {
                    if ((getTickMs() - start) >= timeout_ms) {
                        return false; // Хост не забрал данные (кабель отключён или программа закрыта)
                    }
                }
                //посылаем данные в буффер обмена
                uint8_t chunk = (packet_size - i >= 8) ? 8 : (packet_size - i);
                // 4. Заполняем буфер: сначала обнуляем хвост, затем копируем нужные байты
                memset(_tx_buf, 0, 8);
                memcpy(_tx_buf, packet + i, chunk);
                // 5. Барьер памяти: гарантирует, что данные лягут в _tx_buf ДО поднятия флага
                __asm__ volatile("" ::: "memory");
                _tx_have_data = true;
            }
            return true;
        }

        static bool usb_have_data(){
            return _rx_have_data;
        }

        /*Блокирующая функция чтения данных из usb*/
        static bool usb_read_raw_packet(uint8_t* packet, uint8_t packet_size, uint32_t timeout_ms=USB_TRANSFER_TIMEOUT_MS){
            for(uint16_t i=0; i<packet_size; i+=8){
                uint32_t start = getTickMs();
                // 1. Ждём, пока прерывание USB положит данные и поднимет _rx_have_data
                while (!_rx_have_data) {
                    if ((getTickMs() - start) >= timeout_ms) {
                        return false; // Данные не пришли за отведённое время
                    }
                }
                // 2. Считаем, сколько байт нужно забрать в этот кусок (защита от выхода за границы packet)
                uint8_t chunk = (packet_size - i >= 8) ? 8 : (packet_size - i);
                // 3. Копируем данные из приёмного буфера в пользовательский массив
                memcpy(packet + i, _rx_buf, chunk);
                // 4. Барьер памяти: гарантируем, что чтение завершилось ДО освобождения буфера
                __asm__ volatile("" ::: "memory");
                // 5. Разрешаем прерыванию USB принимать следующий пакет
                _rx_have_data = false;
            }
            return true;
        }
        

    public:
        static bool usb_get_tx_8byte(uint8_t* txBuf){
            if (_tx_have_data){
                memcpy(txBuf, _tx_buf, 8);
                return true;
            }
            return false;
        }

        static bool usb_set_rx_8byte(const uint8_t* rxBuf){
            if (!_rx_have_data){
                memcpy(_rx_buf, rxBuf, 8);
                _rx_have_data = true;
                return true;
            } else return false;
        }
        
        static void usb_tx_8byte_complete(){
            _tx_have_data = false;
        }


        static bool usb_send_result(USB_Result result, USB_ResultError error, const uint8_t* payload=nullptr, uint8_t payloadSize=0){
            alignas(4) USB_ResultHeader header{};
            if (payloadSize>0 && payload==nullptr){
                header.result = USB_Result::FAIL;
                header.error = USB_ResultError::WRONG_RESULT_PARAMS;
                return usb_write_raw_packet(reinterpret_cast<const uint8_t*>(&header), sizeof(USB_ResultHeader));
            };
            if (payloadSize==0 && payload!=nullptr){
                header.result = USB_Result::FAIL;
                header.error = USB_ResultError::WRONG_RESULT_PARAMS;
                return usb_write_raw_packet(reinterpret_cast<const uint8_t*>(&header), sizeof(USB_ResultHeader));
            }
            if (payloadSize>32){
                header.result = USB_Result::FAIL;
                header.error = USB_ResultError::WRONG_RESULT_PAYLOAD_SIZE;
                return usb_write_raw_packet(reinterpret_cast<const uint8_t*>(&header), sizeof(USB_ResultHeader));
            }

            header.result = result;
            header.error = error;
            header.payloadSize = payloadSize;
            bool sendHeader = usb_write_raw_packet(reinterpret_cast<const uint8_t*>(&header), sizeof(header));
            if (sendHeader && payloadSize>0){
                bool sendPayload = usb_write_raw_packet(payload, payloadSize);
                return sendPayload;
            }
            return sendHeader;
        }

        static void process_i2c_query(const USB_QueryHeader& header, uint8_t* payload=nullptr, uint8_t payloadSize=0){
            if (header.i2cAddr < 0x08 || header.i2cAddr > 0x77){
                usb_send_result(USB_Result::FAIL, USB_ResultError::I2C_WRONG_ADDRESS);
            }
            switch(header.command){
                case USB_Command::I2C_PING: {
                    bool isConnected = SoftI2C::ping(header.i2cAddr);
                    uint8_t response = isConnected ? 0x1 : 0x2;
                    usb_send_result(USB_Result::SUCCESS, USB_ResultError::NO_ERROR, &response,1);
                    break;
                }

                case USB_Command::I2C_TRANSMIT: {
                    uint8_t bytesToWrite = header.payloadSize;
                    uint8_t bytesToRead = header.i2cBytesToRead;
                    if (bytesToWrite>32){
                        usb_send_result(USB_Result::FAIL, USB_ResultError::I2C_WRITE_BUFFER_TOO_BIG);
                        return;
                    }
                    if (bytesToRead>32){
                        usb_send_result(USB_Result::FAIL, USB_ResultError::I2C_READ_BUFFER_TOO_BIG);
                        return;
                    }
                    uint8_t i2cRecvBuffer[32] = {0};
                    bool i2cResult = SoftI2C::transfer(header.i2cAddr,payload,bytesToWrite,i2cRecvBuffer,bytesToRead);
                    if (!i2cResult) {
                        usb_send_result(USB_Result::FAIL, USB_ResultError::I2C_COMMUNICATION_ERROR);
                        return;
                    }
                    usb_send_result(USB_Result::SUCCESS, USB_ResultError::NO_ERROR,bytesToRead>0 ? i2cRecvBuffer : nullptr, bytesToRead);
                    break;
                }
                default:
                    usb_send_result(USB_Result::FAIL, USB_ResultError::WRONG_QUERY_COMMAND);
                    break;
            }
        }

        static void process_query(const USB_QueryHeader& header, uint8_t* payload=nullptr, uint8_t payloadSize=0){
            switch(header.command){
                case USB_Command::ECHO:
                    usb_send_result(USB_Result::SUCCESS, USB_ResultError::NO_ERROR, payload, payloadSize);
                    break;
                case USB_Command::DEBUG_GPIO:{
                    uint32_t regs[6] = {
                        GPIOA->CFGLR,
                        GPIOA->INDR,
                        GPIOC->CFGLR,
                        GPIOC->INDR,
                        GPIOD->CFGLR,
                        GPIOD->INDR
                    };
                    usb_send_result(USB_Result::SUCCESS,USB_ResultError::NO_ERROR,reinterpret_cast<const uint8_t*>(regs),sizeof(regs));
                    break;
                }
                case USB_Command::I2C_PING:
                case USB_Command::I2C_TRANSMIT:
                    process_i2c_query(header, payload, payloadSize);
                    break;
                default:
                    usb_send_result(USB_Result::FAIL, USB_ResultError::WRONG_QUERY_COMMAND);
                    break;
            }

        }


        static void main_loop(){
            if (!usb_have_data()) return;

            alignas(4) USB_QueryHeader header{};
            //читаем заголовок входящего пакета
            
            if (!usb_read_raw_packet(reinterpret_cast<uint8_t*>(&header),sizeof(USB_QueryHeader))){
                usb_send_result(USB_Result::FAIL, USB_ResultError::RECIEVE_FAIL);
                return;
            };
            
            uint8_t payload[32] = {0};
            uint8_t payloadSize = header.payloadSize;
            if (payloadSize>sizeof(payload)){
                usb_send_result(USB_Result::FAIL, USB_ResultError::WRONG_QUERY_PAYLOAD_SIZE);
                return;
            }
            if (payloadSize>0){
                bool readPayload = usb_read_raw_packet(payload, payloadSize);
                if (!readPayload){
                    usb_send_result(USB_Result::FAIL, USB_ResultError::RECIEVE_FAIL);
                    return;
                }
            }
            process_query(header, payloadSize > 0 ? payload : nullptr, payloadSize);
          
        }
        
};



int main() {

    SystemInit();

    Delay_Ms(3000);

    

    // Включаем тактирование всех портов (GPIOA, GPIOC, GPIOD)
    funGpioInitAll();
    //initPins();
    
    Delay_Ms(1); // Ensures USB re-enumeration after bootloader or reset; Spec demand >2.5µs ( TDDIS )
    usb_setup();
    
    SoftI2C::init(SoftI2C::I2CSpeed::Standard_100kHz);

    //uint8_t tmp[20];
    //uint32_t i = 0;
	while(1) {
        USB_I2C_Bridge::main_loop();
    }
}


// Коллбэки для rv003usb обязаны иметь C-линковку
extern "C" {

// 1. Устройство -> Linux (вызывается по опросу EP1 IN каждые 10 мс)
void usb_handle_user_in_request(struct usb_endpoint * e, uint8_t * scratchpad, int endp, uint32_t sendtok, struct rv003usb_internal * ist) {
    //void usb_handle_user_in_request( struct usb_endpoint * e, uint8_t * scratchpad, int endp, uint32_t sendtok, struct rv003usb_internal * ist );
    if (endp == 1) {
        // Отправляем ровно 8 байт согласно raw_hid_desc
        alignas(4) static uint8_t tx_buf[8] = {0};
        memset(tx_buf, 0, 8);
        bool need_send = USB_I2C_Bridge::usb_get_tx_8byte(tx_buf);
        if (need_send){
            usb_send_data(tx_buf,8, 0, sendtok);
            USB_I2C_Bridge::usb_tx_8byte_complete();
            return;
        } 
        
    }
    usb_send_empty(sendtok);
}

// 2. Linux -> Устройство (вызывается при write() в /dev/hidrawX на EP1 OUT)
void usb_handle_user_data(struct usb_endpoint * e, int current_endpoint, uint8_t * data, int len, struct rv003usb_internal * ist) {
    //void usb_handle_user_data( struct usb_endpoint * e, int current_endpoint, uint8_t * data, int len, struct rv003usb_internal * ist );
    if (current_endpoint == 1 && len > 0) {
        if (len==8) {
            USB_I2C_Bridge::usb_set_rx_8byte(data);
        }
    }
}


} // extern "C"