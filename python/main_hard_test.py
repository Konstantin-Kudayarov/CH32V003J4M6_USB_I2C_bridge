import os
import struct
import time
from i2c_protocol import UsbI2cHost, UsbI2cCommand, UsbResult, UsbResultError

DEVICE_PATH = "/dev/ch32_i2c"

def pack_raw_header(
    cmd: int,
    payload_size: int,
    i2c_addr: int = 0,
    i2c_write: int = 0,
    i2c_read: int = 0,
    r0: int = 0,
    r1: int = 0,
    r2: int = 0,
) -> bytes:
    return struct.pack(
        "<BBBBBBBBB",
        0x00,          # Report ID для hidraw
        cmd & 0xFF,
        payload_size & 0xFF,
        i2c_addr & 0xFF,
        i2c_write & 0xFF,
        i2c_read & 0xFF,
        r0 & 0xFF,
        r1 & 0xFF,
        r2 & 0xFF,
    )

def pack_raw_chunk(data: bytes) -> bytes:
    return b"\x00" + data[:8].ljust(8, b"\x00")

def send_raw_and_inspect(bridge: UsbI2cHost, name: str, raw_packets: list[bytes], wait: float = 0.25) -> None:
    print(f"\n--- Тест: {name} ---")
    if bridge.fd is None and not bridge._open_device():
        print("[SKIP] Устройство /dev/ch32_i2c не подключено")
        return

    bridge._flush_rx()

    for idx, pkt in enumerate(raw_packets):
        try:
            os.write(bridge.fd, pkt)
        except OSError as e:
            print(f"[WRITE ERR] на пакете #{idx}: {e}")
            return

    # Читаем заголовок ответа
    ans = bridge._read_packet(wait)
    if not ans or len(ans) < 8:
        print("[TIMEOUT] Мост не ответил (возможно, ждёт недостающие пакеты или завис)")
        # Проверяем, жив ли мост после зависания/таймаута
        alive = bridge.ping_bridge()
        print(f"  -> Проверка пульса после теста (ping_bridge): {'ЖИВ' if alive else 'МЁРТВ / В РЕБУТЕ'}")
        return

    res_code = ans[0]
    err_code = ans[1]
    resp_len = ans[2]

    try:
        res_name = UsbResult(res_code).name
    except ValueError:
        res_name = f"RAW_RES(0x{res_code:02X})"

    try:
        err_name = UsbResultError(err_code).name
    except ValueError:
        err_name = f"RAW_ERR({err_code})"

    print(f"Ответ заголовка: result={res_name}, error={err_name}, payloadSize={resp_len}, raw={ans.hex(' ')}")

    # Вычитываем хвост, если мост решил что-то отдать
    if resp_len > 0:
        chunks = (resp_len + 7) // 8
        for i in range(chunks):
            c = bridge._read_packet(wait)
            print(f"  data[{i}]: {c.hex(' ') if c else 'TIMEOUT'}")

    # Контрольный пинг, что state-machine в МК не заклинило
    alive = bridge.ping_bridge()
    print(f"  -> Контрольный ping_bridge после теста: {'OK' if alive else 'FAIL (МК заклинило!)'}")

def main() -> None:
    bridge = UsbI2cHost(DEVICE_PATH)

    try:
        # 1. Заголовок врёт в большую сторону: заявлено 35 байт (> MAX 32), прислано 5 байт
        # Ожидаем мгновенный отказ WRONG_QUERY_PAYLOAD_SIZE без ожидания пакетов
        send_raw_and_inspect(
            bridge,
            "Заявлено 35 байт (>32), реально отправлено 5 байт",
            [
                pack_raw_header(UsbI2cCommand.ECHO, payload_size=35),
                pack_raw_chunk(b"\x11\x22\x33\x44\x55"),
            ],
        )

        # 2. Заголовок врёт в большую сторону в пределах лимита: заявлено 24 байта (3 пакета), прислано 5 байт (1 пакет)
        # Проверяем, как МК выходит из состояния ожидания недосланных пакетов (по таймауту или при новом заголовке)
        send_raw_and_inspect(
            bridge,
            "Заявлено 24 байта (3 пакета), реально прислан только 1 пакет (5 байт)",
            [
                pack_raw_header(UsbI2cCommand.ECHO, payload_size=24),
                pack_raw_chunk(b"\xAA\xBB\xCC\xDD\xEE"),
            ],
            wait=0.5,
        )

        # 3. Заголовок врёт в меньшую сторону: заявлено 5 байт (1 пакет), а вдогонку шлём 3 пакета (24 байта)
        # Лишние 2 пакета не должны сломать парсер или восприняться как валидная команда
        send_raw_and_inspect(
            bridge,
            "Заявлено 5 байт (1 пакет), реально впихнуто 3 пакета (24 байта)",
            [
                pack_raw_header(UsbI2cCommand.ECHO, payload_size=5),
                pack_raw_chunk(b"\x01\x02\x03\x04\x05"),
                pack_raw_chunk(b"\x99\x99\x99\x99\x99\x99\x99\x99"),
                pack_raw_chunk(b"\x88\x88\x88\x88\x88\x88\x88\x88"),
            ],
        )

        # 4. Несуществующая команда (например, 0xFF и 0x00)
        send_raw_and_inspect(
            bridge,
            "Неизвестная команда cmd=0xFF с payloadSize=8",
            [
                pack_raw_header(0xFF, payload_size=8),
                pack_raw_chunk(b"\xDE\xAD\xBE\xEF"),
            ],
        )

        # 5. Заявлено payloadSize = 255 (проверка на переполнение uint8_t при округлении вверх (size + 7) / 8!)
        # ВНИМАНИЕ: в C++ (uint8_t)(255 + 7) == 6, если не привести к uint16_t!
        send_raw_and_inspect(
            bridge,
            "Переполнение uint8_t: payloadSize=255",
            [
                pack_raw_header(UsbI2cCommand.ECHO, payload_size=255),
            ],
        )

        # 6. Некорректные I2C параметры (адрес > 127, запись > 32, чтение > 32)
        send_raw_and_inspect(
            bridge,
            "I2C TRANSMIT с адресом 0xFE (> 0x7F)",
            [
                pack_raw_header(UsbI2cCommand.TRANSMIT, payload_size=0, i2c_addr=0xFE, i2c_write=0, i2c_read=1),
            ],
        )

        send_raw_and_inspect(
            bridge,
            "I2C TRANSMIT с i2cBytesToRead=100 (> 32)",
            [
                pack_raw_header(UsbI2cCommand.TRANSMIT, payload_size=0, i2c_addr=0x50, i2c_write=0, i2c_read=100),
            ],
        )

    finally:
        bridge.close()

if __name__ == "__main__":
    main()