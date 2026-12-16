import os
import sys
import select
from enum import IntFlag, Enum, auto
from logger import Logger
import struct
import time
import errno

from pathlib import Path

import usb.core
import usb.util



import fcntl
from contextlib import contextmanager
from typing import Iterator

from dataclasses import dataclass

class UsbResult(IntFlag):
    UNKNOWN =   0x0
    SUCCESS =   0b10000000
    FAIL =      0b01000000

class UsbI2cCommand(IntFlag):
    ECHO = 1
    PING = 2
    TRANSMIT = 3
    DEBUG_GPIO = 4
    
class UsbResultError(IntFlag):
    NO_ERROR = 0
    
    RECIEVE_FAIL = 1
    RECIEVE_BUSY = 2
    
    WRONG_RESULT_PARAMS = 3
    WRONG_RESULT_PAYLOAD_SIZE = 4
    
    WRONG_QUERY_COMMAND = 5
    WRONG_QUERY_PAYLOAD_SIZE = 6
    
    I2C_WRONG_ADDRESS = 100
    I2C_READ_BUFFER_TOO_BIG = 101
    I2C_WRITE_BUFFER_TOO_BIG = 102
    I2C_COMMUNICATION_ERROR = 103
    
#USB_QueryHeader
# UsbI2cCommand     1 byte
# payloadSize       1 byte
# i2cAddr           1 byte
# i2cWrite          1 byte
# i2cBytesToRead    1 byte
# reversed (zero)   3 bytes
# strongly 8 bytes of header
# other payload packets 8 bytealigned if payloadSize > 0 (max 32 byte)

# USB_result_header
# UsbResult         1 byte
# UsbResultError    1 byte
# payloadSize       1 byte
# reserver (zero)   5 byte
# strongly 8 bytes of header
# other payload packets 8 bytealigned if payloadSize > 0 (max 32 byte)

logger = Logger.get_logger(__name__)

class UsbProtocol(Enum):
    HIDRAW = auto()
    PYUSB = auto()  # или LIBUSB — чуть точнее отражает суть, чем просто USB
    
@dataclass
class UsbDeviceInfo:
    name: str
    port: str
    bus: int
    address: int
    usb_path: str
    hidraw_path: str | None = None
    
class UsbI2cHost:
    PACKET_SIZE = 8
    MAX_PAYLOAD_SIZE = 32
    ENDP_IN = 0x81
    ENDP_OUT = 0x01
    
    device = None
    device_path = None
    _poller = None
    connected = False
    protocol: UsbProtocol
    
    @classmethod
    def find_devices_by_name(cls, exact_name: str = "RV003USB I2C bridge") -> list[dict]:
        """Находит все USB-устройства на шине по точному совпадению имени."""
        found = []
        usb_devices_dir = Path("/sys/bus/usb/devices")

        if not usb_devices_dir.exists():
            return found

        for dev_dir in sorted(usb_devices_dir.iterdir()):
            # Пропускаем интерфейсы (1-1:1.0) и корневые хабы (usb1)
            if ":" in dev_dir.name or dev_dir.name.startswith("usb"):
                continue

            product_file = dev_dir / "product"
            if not product_file.exists():
                continue

            try:
                product = product_file.read_text(encoding="utf-8", errors="ignore").strip()
                mfg_file = dev_dir / "manufacturer"
                manufacturer = mfg_file.read_text(encoding="utf-8", errors="ignore").strip() if mfg_file.exists() else ""
            except OSError:
                continue

            full_name = f"{manufacturer} {product}".strip()

            # Строгое сравнение по точному совпадению
            if exact_name not in (full_name, product):
                continue

            bus = int((dev_dir / "busnum").read_text().strip())
            address = int((dev_dir / "devnum").read_text().strip())

            # Проверяем, есть ли у этого устройства привязанный /dev/hidrawX
            hidraw_matches = list(dev_dir.glob("**/hidraw/hidraw*"))
            hidraw_path = f"/dev/{hidraw_matches[0].name}" if hidraw_matches else None

            found.append(
                UsbDeviceInfo(
                    name=full_name,
                    port=dev_dir.name,
                    bus=bus,
                    address=address,
                    usb_path=f"/dev/bus/usb/{bus:03d}/{address:03d}",
                    hidraw_path=hidraw_path,
                )
            )
        return found
        
    
    @classmethod
    def _connect(cls, device_path: str, protocol: UsbProtocol):
        fd = None
        dev = None
        cls.protocol = protocol
        path = Path(os.path.realpath(device_path))
        if protocol == UsbProtocol.HIDRAW and not path.name.startswith("hidraw"):
            logger.error(f"Для устройства: {device_path} протокол {protocol} не подходит") 
            return False
        if protocol == UsbProtocol.PYUSB and not path.parent.parent == Path("/dev/bus/usb"):
            logger.error(f"Для устройства: {device_path} протокол {protocol} не подходит") 
            return False
            
            
        try:
            
            if cls.protocol == UsbProtocol.HIDRAW:
                fd = os.open(device_path, os.O_RDWR | os.O_NONBLOCK)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                cls._poller = select.poll()
                cls._poller.register(fd, select.POLLERR | select.POLLHUP | select.POLLNVAL)
                cls.device = fd
            elif cls.protocol == UsbProtocol.PYUSB:
                bus = int(path.parent.name)
                address = int(path.name)
                if bus is None or address is None:
                    logger.error(f"Не удалось определить адрес для устройства {device_path}")
                    return False
                dev = usb.core.find(bus=bus, address=address)
                if dev is None:
                    raise RuntimeError(f"Устройство {bus:04x}:{address:04x} не найдено")
                # Отключаем стандартный драйвер hidraw в Linux, если он активен
                if dev.is_kernel_driver_active(0):
                    dev.detach_kernel_driver(0)
                dev.set_configuration()
                usb.util.claim_interface(dev, 0)
                cls.device = dev
            
            cls.device_path = device_path
            cls.connected = True
            return True
            
        except Exception as ex:
            logger.error(f"Ошибка подключения {device_path}: {ex}")
            if fd is not None:
                os.close(fd)
            return False
    
    @classmethod
    def _get_usb_bus_address(cls, device_path: str) -> tuple[int, int]:
        real_dev = Path(os.path.realpath(device_path))
        # 1. Виртуальный путь с VID/PID вида /dev/bus/usb/1209/c003
        # Проверяем, что обе части — 4-значные hex-строки (не путать с /dev/bus/usb/001/005)
        if (
            real_dev.parent.parent == Path("/dev/bus/usb")
            and len(real_dev.parent.name) == 4
            and len(real_dev.name) == 4
        ):
            vid = int(real_dev.parent.name, 16)
            pid = int(real_dev.name, 16)
            dev = usb.core.find(idVendor=vid, idProduct=pid)
            if dev is None:
                raise RuntimeError(f"USB-устройство {vid:04x}:{pid:04x} не найдено")
            return dev.bus, dev.address

        # 2. Реальный путь или симлинк на /dev/bus/usb/001/005
        if real_dev.parent.parent == Path("/dev/bus/usb"):
            return int(real_dev.parent.name), int(real_dev.name)

        # 3. Реальный путь или симлинк на /dev/hidrawX (например, /dev/ch32_i2c)
        sys_device = Path(f"/sys/class/hidraw/{real_dev.name}/device").resolve()
        for parent in [sys_device, *sys_device.parents]:
            bus_file = parent / "busnum"
            dev_file = parent / "devnum"
            if bus_file.exists() and dev_file.exists():
                return int(bus_file.read_text().strip()), int(dev_file.read_text().strip())

        raise RuntimeError(f"Не удалось определить USB bus/address для {device_path}")
    
    @classmethod
    def _disconnect(cls):
        if cls.device is None:
            cls.device_path = None
            cls._poller = None
            cls.connected = False
            return True
        else:
            cur_device = cls.device
            cur_path = cls.device_path
            cur_protocol = cls.protocol
            
            cls.device_path = None
            cls.device = None
            cls._poller = None
            cls.connected = False
            
            try:
                if cls.protocol == UsbProtocol.HIDRAW:
                    os.close(cur_device)
                elif cur_protocol == UsbProtocol.PYUSB:
                    try:
                        usb.util.release_interface(cur_device, 0)
                        if not cur_device.is_kernel_driver_active(0):
                            cur_device.attach_kernel_driver(0)
                    except usb.core.USBError:
                        # Игнорируем, если устройство уже физически отключено от USB
                        pass
                    finally:
                        usb.util.dispose_resources(cur_device)
            except Exception as ex:
                logger.error(f"Ошибка отключения {cur_path}: {ex}")
                return False
        return True
                
    @classmethod
    def connect(cls, device_path: str, reconnect: bool, protocol: UsbProtocol)->bool:
        if cls.connected:
            if reconnect:
                cls._disconnect()
            else:
                return False
                
        if not cls.connected:
            return cls._connect(device_path, protocol)
        return False
            
    @classmethod
    def disconnect(cls):
        cls._disconnect()
   
    @classmethod
    def is_alive(cls) -> bool:
        if cls.device is None:
            return False

        try:
            if cls.protocol == UsbProtocol.HIDRAW:
                if cls._poller is None:
                    return False
                # Возвращает True, если список событий ошибок/обрыва пуст
                return not cls._poller.poll(0)

            elif cls.protocol == UsbProtocol.PYUSB:
                # Проверяем доступность устройства на шине USB
                return cls.device.get_active_configuration() is not None

        except (OSError, ValueError, usb.core.USBError):
            return False

        return False
    
    @classmethod
    def _flush_rx(cls, settle_timeout: float = 0.02, flush_timeout: float = 1.0) -> bool:
        """Вычитывает всё из буфера и ждёт settle_timeout, чтобы поймать долетающие IN-пакеты."""
        if cls.device is None:
            return False

        deadline = time.monotonic() + flush_timeout

        if cls.protocol == UsbProtocol.HIDRAW:
            fd = cls.device
            while time.monotonic() < deadline:
                try:
                    rlist, _, _ = select.select([fd], [], [], settle_timeout)
                    if not rlist:
                        # За время settle_timeout новых данных не пришло — буфер чист
                        return True

                    data = os.read(fd, cls.PACKET_SIZE + 1)
                    if not data:
                        # Вернулся b"" (EOF) — устройство физически отключили
                        cls._disconnect()
                        return False
                except OSError as ex:
                    if ex.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        continue
                    logger.error(f"Ошибка при очистке буфера {cls.device_path}: {ex}")
                    cls._disconnect()
                    return False
                except ValueError:
                    cls._disconnect()
                    return False

        elif cls.protocol == UsbProtocol.PYUSB:
            dev = cls.device
            # pyusb принимает таймаут в миллисекундах (минимум 1 мс)
            timeout_ms = max(1, int(settle_timeout * 1000))
            while time.monotonic() < deadline:
                try:
                    # 0x81 — EP1 IN, размер ровно PACKET_SIZE (8 байт без Report ID)
                    data = dev.read(cls.ENDP_IN, cls.PACKET_SIZE, timeout=timeout_ms)
                    if len(data)==0:
                        return True
                except usb.core.USBTimeoutError:
                    # Таймаут чтения означает, что за settle_timeout новых пакетов не пришло
                    return True
                except usb.core.USBError as ex:
                    # В старых версиях pyusb таймаут может приходить как общий USBError с errno 110
                    if ex.errno == errno.ETIMEDOUT:
                        return True
                    logger.error(f"Ошибка USB при очистке буфера {cls.device_path}: {ex}")
                    cls._disconnect()
                    return False

        logger.warning(f"Не удалось очистить буфер целиком, произошел таймаут очистки RX буфера для {cls.device_path}")
        return False
    

    @staticmethod
    def _build_packets(cmd: UsbI2cCommand, payload: bytes = b"", i2c_addr: int = 0, i2c_write: int = 0, i2c_bytes_to_read: int = 0,) -> list[bytes]:
        if len(payload) > UsbI2cHost.MAX_PAYLOAD_SIZE:
            raise ValueError(
                f"Размер payload ({len(payload)}) превышает максимум {UsbI2cHost.MAX_PAYLOAD_SIZE} байт"
            )

        header_packet = struct.pack(
            "<BBBBBBBBB",
            0x00,               # Report ID для Linux hidraw
            int(cmd),           # UsbI2cCommand (1 byte)
            len(payload),       # payloadSize (1 byte)
            i2c_addr,           # i2cAddr (1 byte)
            i2c_write,          # i2cWrite (1 byte)
            i2c_bytes_to_read,  # i2cBytesToRead (1 byte)
            0, 0, 0             # reserved (3 bytes)
        )

        packets = [header_packet]
        for offset in range(0, len(payload), UsbI2cHost.PACKET_SIZE):
            chunk = payload[offset : offset + UsbI2cHost.PACKET_SIZE]
            padded_chunk = chunk.ljust(UsbI2cHost.PACKET_SIZE, b"\x00")
            packets.append(b"\x00" + padded_chunk)
        return packets

    @classmethod
    def _read_packet(cls, timeout: float) -> bytes | None:
        if not cls.connected:
            logger.error(f"Ошибка при чтении пакета, связь не установлена")
            return None
        if cls.protocol == UsbProtocol.HIDRAW:
            fd = cls.device
            try:
                rlist, _, _ = select.select([fd], [], [], timeout)
                if not rlist:
                    return None

                data = os.read(fd, cls.PACKET_SIZE + 1)
                if not data:
                    logger.error(f"Устройство {cls.device_path} отключено при чтении")
                    cls._disconnect()
                    return None

                if len(data) == cls.PACKET_SIZE + 1 and data[0] == 0x00:
                    return data[1:]
                return data

            except OSError as ex:
                if ex.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return None
                logger.error(f"Ошибка чтения из {cls.device_path}: {ex}")
                cls._disconnect()
                return None

            except ValueError:
                cls._disconnect()
                return None

        elif cls.protocol == UsbProtocol.PYUSB:
            dev = cls.device
            timeout_ms = max(1, int(timeout * 1000))
            try:
                data = dev.read(cls.ENDP_IN, cls.PACKET_SIZE, timeout=timeout_ms)
                if len(data)==0:
                    return None
                return bytes(data)

            except usb.core.USBTimeoutError:
                return None

            except usb.core.USBError as ex:
                if ex.errno == errno.ETIMEDOUT:
                    return None
                logger.error(f"Ошибка USB при чтении из {cls.device_path}: {ex}")
                cls._disconnect()
                return None

        return None

    @classmethod
    def _send_packets(cls, packets: list[bytes], wait_timeout: float = 0.5) -> bytes | None:
        if not cls.connected or cls.device is None:
            logger.error("Ошибка отправки пакетов: связь не установлена")
            return None

        if not cls._flush_rx():
            return None

        # 1. Отправка пакетов запроса (заголовок + payload)
        if cls.protocol == UsbProtocol.HIDRAW:
            fd = cls.device
            for packet in packets:
                try:
                    os.write(fd, packet)
                except OSError as ex:
                    logger.error(f"Ошибка записи в {cls.device_path}: {ex}")
                    cls._disconnect()
                    return None

        elif cls.protocol == UsbProtocol.PYUSB:
            dev = cls.device
            write_timeout_ms = max(1, int(wait_timeout * 1000))
            for packet in packets:
                # Убираем ведущий байт Report ID (0x00), если пакет сформирован под hidraw (9 байт)
                out_data = packet[1:] if (len(packet) == cls.PACKET_SIZE + 1 and packet[0] == 0x00) else packet
                try:
                    dev.write(cls.ENDP_OUT, out_data, timeout=write_timeout_ms)
                except usb.core.USBError as ex:
                    logger.error(f"Ошибка USB при записи в {cls.device_path}: {ex}")
                    cls._disconnect()
                    return None

        # 2. Читаем заголовок ответа (USB_result_header, 8 байт)
        answer = cls._read_packet(wait_timeout)
        if not answer or len(answer) < cls.PACKET_SIZE:
            logger.error(f"Таймаут или неполный заголовок ответа от {cls.device_path}")
            return None

        try:
            result = UsbResult(answer[0])
        except ValueError:
            result = UsbResult.UNKNOWN

        payload_size = answer[2]

        if result != UsbResult.SUCCESS:
            try:
                error_name = UsbResultError(answer[1]).name
            except ValueError:
                error_name = f"UNKNOWN_ERROR({answer[1]})"
            logger.error(f"При работе с {cls.device_path} получена ошибка {error_name}")
            return None

        if payload_size == 0:
            return b""

        # 3. Читаем пакеты полезной нагрузки
        receive_count = (payload_size + cls.PACKET_SIZE - 1) // cls.PACKET_SIZE
        raw_payload = bytearray()

        for i in range(receive_count):
            chunk = cls._read_packet(wait_timeout)
            if not chunk or len(chunk) < cls.PACKET_SIZE:
                logger.error(f"Таймаут при чтении пакета {i + 1}/{receive_count} от {cls.device_path}")
                return None
            raw_payload.extend(chunk)

        return bytes(raw_payload[:payload_size])

    @classmethod
    def ping_bridge(cls) -> bool:
        packets = cls._build_packets(UsbI2cCommand.ECHO)
        response = cls._send_packets(packets)
        return response is not None

    @classmethod
    def ping_bridge_payload(cls, payload: bytes = b"\x01\x02\x03\x04\x05\x06\x07\x08\x09") -> bytes | None:
        packets = cls._build_packets(UsbI2cCommand.ECHO, payload=payload)
        return cls._send_packets(packets)
    
    @classmethod
    def ping_i2c_device(cls, device_addr: int) -> bool:
        """Проверяет наличие I2C-устройства по 7-битному адресу (ожидает ACK)."""
        if not (0x00 <= device_addr <= 0x7F):
            raise ValueError(f"Некорректный 7-битный I2C-адрес: {hex(device_addr)}")
        packets = cls._build_packets(UsbI2cCommand.PING,i2c_addr=device_addr,)
        response = cls._send_packets(packets)
        if response is None:
            logger.error(f"Сбой связи с USB-мостом на адресе 0x{device_addr:02X}")
            return False
        return len(response) > 0 and response[0] == 1
    
    @classmethod
    def scan_i2c_bus(cls, start_addr: int = 0x08, end_addr: int = 0x77) -> list[int]:
        """Сканирует стандартный диапазон 7-битных адресов I2C и возвращает список найденных."""
        found_devices: list[int] = []
        for addr in range(start_addr, end_addr + 1):
            if cls.ping_i2c_device(addr):
                found_devices.append(addr)
        return found_devices
        
    
    @classmethod
    def i2c_transmit(cls, device_addr: int, payload: bytes = b"", bytes_to_read: int = 0, wait_timeout: float = 0.5,) -> bytes | None:
        """Выполняет запись и/или чтение данных по I2C.
        Возвращает прочитанные байты (b"" при чисто записи) или None при ошибке.
        """
        if not (0x00 <= device_addr <= 0x7F):
            raise ValueError(f"Некорректный 7-битный I2C-адрес: {hex(device_addr)}")

        if len(payload) > cls.MAX_PAYLOAD_SIZE:
            raise ValueError(f"Размер записываемых данных ({len(payload)}) превышает {cls.MAX_PAYLOAD_SIZE} байт")

        if not (0 <= bytes_to_read <= cls.MAX_PAYLOAD_SIZE):
            raise ValueError( f"Количество байт для чтения ({bytes_to_read}) должно быть от 0 до {cls.MAX_PAYLOAD_SIZE}" )

        if not payload and bytes_to_read == 0:
            raise ValueError("Необходимо передать payload для записи и/или указать bytes_to_read > 0")
        packets = cls._build_packets( cmd=UsbI2cCommand.TRANSMIT, payload=payload, i2c_addr=device_addr, i2c_write=len(payload), i2c_bytes_to_read=bytes_to_read,)
        return cls._send_packets(packets, wait_timeout=wait_timeout)
        