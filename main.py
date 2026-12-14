import os
import select
import time
from enum import IntFlag


class BasicCommand(IntFlag):
    ECHO            = 0xFF
    #asnwer: 8 bytes = send data
    I2C             = 0xA5
    #asnwer: variable bytes 8 byte aligned
    # header  
    #       0xA5,           packet_size,        0x00 * 6
    # body: 
    #       CommandResult,  i2cAddr,            recvBytesCount,     recvBuffer(sizeof recvBytesCount)
    DEVICE_ID       = 0x01
    #answer: 8 bytes = 0x01 + 0xFF * 7 


class I2CCommand(IntFlag):
    CMD_I2C_CMD         = 0b10000000
    CMD_I2C_PING        = 0b01000000
    CMD_I2C_TRANSFER    = 0b00100000
    

class CommandResult(IntFlag):
    CMD_SUCCESS =               0b10000000
    CMD_UNKNOWN=                0b01000000
    CMD_WRONG_ARGUMENTS=        0b00100000
    CMD_I2C_FAILED=             0b00010000
    CMD_TOO_BIG=                0b00001000
        
    RECIEVE_FAILED =            0b00000001
    RECIEVE_BUFFER_NOT_EMPTY =  0b00000011



class USB_I2C_Host:
    def __init__(self, device_path="/dev/hidraw0"):
        # Открываем устройство в неблокирующем режиме
        self.fd = os.open(device_path, os.O_RDWR | os.O_NONBLOCK)

    def send_echo(self):
        packet = b'\0x00\0xFF'+b'0x00'*7
        os.write(self.fd, packet)





    def close(self):
        os.close(self.fd)

    def send_packet(self, payload: bytes):
        """Разбивает пакет (до 32 байт) на 8-байтные USB HID фреймы с добавлением длины в 0-й байт."""
        pkt_len = len(payload)
        if pkt_len == 0 or pkt_len > 32:
            raise ValueError("Длина пакета должна быть от 1 до 32 байт")

        # Добавляем байт длины в начало потока
        stream = bytes([pkt_len]) + payload

        # Отправляем фреймами ровно по 8 байт (дополняя хвост нулями)
        for i in range(0, len(stream), 8):
            chunk = stream[i:i+8]
            if len(chunk) < 8:
                chunk = chunk.ljust(8, b'\x00')
            
            # Для Linux hidraw: если Report ID не используется (0), отправляем ровно 8 байт.
            # (Если в дескрипторе задан Report ID, добавьте b'\x00' в начало: b'\x00' + chunk)
            os.write(self.fd, b'\x00'+chunk)
            
            # Небольшая пауза, чтобы CH32V003 успел обработать прерывание OUT между фреймами
            time.sleep(0.005)

    def recv_packet(self, timeout=1.0) -> bytes:
        """Собирает ответный пакет из 8-байтных фреймов по первому байту длины."""
        buf = bytearray()
        expected_len = None
        deadline = time.monotonic() + timeout

        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError("Таймаут ожидания ответа от CH32V003")

            r, _, _ = select.select([self.fd], [], [], rem)
            if not r:
                raise TimeoutError("Таймаут ожидания ответа от CH32V003")

            frame = os.read(self.fd, 8)
            if not frame:
                continue

            if expected_len is None:
                expected_len = frame[0]
                if expected_len == 0 or expected_len > 32:
                    raise ValueError(f"Некорректная длина ответа: {expected_len}")
                buf.extend(frame[1:1 + expected_len])
            else:
                need = expected_len - len(buf)
                buf.extend(frame[:need])

            if len(buf) >= expected_len:
                return bytes(buf[:expected_len])

    def transfer(self, cmd: int, *args: int, timeout=1.0) -> bytes:
        """Отправляет команду с аргументами и возвращает ответ."""
        payload = bytes([cmd, *args])
        self.send_packet(payload)
        return self.recv_packet(timeout=timeout)


if __name__ == "__main__":
    # Укажите ваш актуальный номер hidraw (например, /dev/hidraw0 или /dev/hidraw1)
    bridge = USB_I2C_Host("/dev/ch32_i2c")

    try:
        bridge.send_echo()
        resp = bridge.recv_packet()
        print(f"Ответ (hex): {resp.hex(' ')}")

        #print(f"Ответ (hex): {resp.hex(' ')}")


        #print("1. Запрос состояния устройства (CMD_DEVICE_STATE)...")
        #resp = bridge.transfer(Command.CMD_DEVICE_STATE)
        #print(f"Ответ (hex): {resp.hex(' ')} -> статус: {CommandResult(resp[0]).name}")

        #print("\n2. Тест I2C команды (CMD_I2C_CMD)...")
        #resp = bridge.transfer(Command.CMD_I2C_CMD | Command.CMD_I2C_SEND_START, 0x50)
        #print(f"Ответ (hex): {resp.hex(' ')}")

    finally:
        bridge.close()
