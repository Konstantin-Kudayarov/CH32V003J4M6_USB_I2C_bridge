import time
from i2c_protocol import UsbI2cHost  # замени на имя файла с классом UsbI2cHost
from i2c_protocol import UsbI2cCommand
from i2c_protocol import UsbProtocol
import os
import struct
import i2c_devices



from i2c_devices import LM74ADevice

def get_temperature(device_path: str = "/dev/ch32_i2c") -> None:
    result = UsbI2cHost.find_devices_by_name("RV003USB I2C bridge")
    if not result:
        print("RV003USB I2C bridge not found")
        return
    print("RV003USB I2C bridge found")
    if result[0].hidraw_path:
        UsbI2cHost.connect(result[0].hidraw_path, True, UsbProtocol.HIDRAW)
        lm75 = LM74ADevice(UsbI2cHost)
        temp = lm75.get_temperature()
        if temp is not None:
            print(f"Температура: {temp:.2f} °C - hidraw")
        else:
            print("Ошибка чтения температуры (таймаут или сбой шины) - hidraw")
        UsbI2cHost.disconnect()
    
    if result[0].usb_path:
        UsbI2cHost.connect(result[0].usb_path, True, UsbProtocol.PYUSB)
        lm75 = LM74ADevice(UsbI2cHost)
        temp = lm75.get_temperature()
        if temp is not None:
            print(f"Температура: {temp:.2f} °C - pyusb")
        else:
            print("Ошибка чтения температуры (таймаут или сбой шины) - pyusb")
        UsbI2cHost.disconnect()
       
    print(result)
    return
    
    
    
    lm75 = LM74ADevice(UsbI2cHost)

    try:
        while True:
            # Если связь не установлена или оборвалась — пытаемся подключиться
            if not UsbI2cHost.connected or not UsbI2cHost.is_alive():
                if not UsbI2cHost.connect(device_path, True, UsbProtocol.PYUSB):
                    print(f"Ожидание устройства {device_path}...")
                    time.sleep(2)
                    continue
                print(f"Подключено к {device_path}")

            temp = lm75.get_temperature()
            if temp is not None:
                print(f"Температура: {temp:.2f} °C")
            else:
                print("Ошибка чтения температуры (таймаут или сбой шины)")

            time.sleep(2)

    except KeyboardInterrupt:
        print("\nОстановка опроса...")
    finally:
        UsbI2cHost._disconnect()
    

def main_debug()->None:
    device_path = "/dev/ch32_i2c"
    if not os.path.exists(device_path):
        print(f"Ошибка: устройство {device_path} не найдено (проверьте подключение или правила udev).")
        return

    print(f"Проверка связи с мостом {device_path}...")
    if not UsbI2cHost.ping_bridge(device_path):
        print("Ошибка: USB-I2C мост не отвечает на ECHO.")
        return
    data = UsbI2cHost._send_packets(device_path, UsbI2cHost._build_packets(UsbI2cCommand.DEBUG_GPIO))
    if data and len(data) == 16:
        pa_cfg, pa_idr, pd_cfg, pd_idr = struct.unpack("<IIII", data)
        print(f"GPIOA->CFGLR: 0x{pa_cfg:08X} | INDR: 0x{pa_idr:08X} (PA1={(pa_idr>>1)&1}, PA2={(pa_idr>>2)&1})")
        print(f"GPIOD->CFGLR: 0x{pd_cfg:08X} | INDR: 0x{pd_idr:08X} (PD6={(pd_idr>>6)&1})")
    else:
        print(f"Wrong data result")
       

def main_scan()->None:
    device_path = "/dev/ch32_i2c"
    if not UsbI2cHost.connect(device_path, False):
        print(f"Ошибка связи")

    print(f"Проверка связи с мостом {device_path}...")
    if not UsbI2cHost.ping_bridge():
        print("Ошибка: USB-I2C мост не отвечает на ECHO.")
        return

    print("Сканирование шины I2C (0x08..0x77)...\n")
    found = set(UsbI2cHost.scan_i2c_bus())

    # Вывод красивой таблицы в стиле утилиты i2cdetect
    print("     0  1  2  3  4  5  6  7  8  9  a  b  c  d  e  f")
    for row in range(0x00, 0x80, 0x10):
        line = [f"{row:02x}:"]
        for col in range(0x10):
            addr = row + col
            if addr < 0x08 or addr > 0x77:
                line.append("  ")
            elif addr in found:
                line.append(f"{addr:02x}")
            else:
                line.append("--")
        print(" ".join(line))

    print(f"\nНайдено устройств: {len(found)}")
    if found:
        print("Адреса:", ", ".join(f"0x{addr:02X}" for addr in sorted(found)))
    

def main() -> None:
    device_path = "/dev/ch32_i2c"
    bridge = UsbI2cHost(device_path)

    try:
        for size in range(1, 36):
            sent = os.urandom(size)
            try:
                received = bridge.ping_bridge_payload(sent)
                if received is None:
                    print(f"[ERR] size={size:2d} — нет ответа от моста")
                elif received == sent:
                    print(f"[OK]  size={size:2d} — совпало ({len(received)} байт)")
                else:
                    print(
                        f"[MISMATCH] size={size:2d}\n"
                        f"  отправлено ({len(sent)}): {sent.hex(' ')}\n"
                        f"  получено   ({len(received)}): {received.hex(' ')}"
                    )
            except ValueError as e:
                print(f"[EXC] size={size:2d} — поймано исключение: {e}")

            time.sleep(0.001)

    except KeyboardInterrupt:
        print("\nОстановка...")
    finally:
        bridge.close()

if __name__ == "__main__":
    get_temperature()