
from i2c_protocol import UsbI2cHost
from logger import Logger
from enum import Enum, IntFlag, auto
import struct

logger = Logger.get_logger(__name__)


class I2cDeviceType(Enum):
    UNKNOWN = 0
    TEMPERATURE_SENSOR = 1
    

    
class I2cDeviceCapabilities(IntFlag):
    NONE = 0
    COMMON_GET_REGISTER = auto()
    COMMON_SET_REGISTER = auto()
    
    #TEMPERATURE_SENSOR 
    TEMPERATURE_SENSOR_GET_TEMPERATURE = auto()
    


def get_i2c_device_default_capabilities(device_type: I2cDeviceType) -> I2cDeviceCapabilities:
    default_capabilities = I2cDeviceCapabilities.NONE

    if device_type == I2cDeviceType.UNKNOWN:
        return default_capabilities

    prefix = f"{device_type.name}_"

    for cap in I2cDeviceCapabilities:
        if cap.name and cap.name.startswith(prefix):
            default_capabilities |= cap
    return default_capabilities
            

class I2cDevice:
    name = ""
    addr = 0x75
    protocol: UsbI2cHost
    device_type: I2cDeviceType
    device_capabilites: I2cDeviceCapabilities
    
    def __init__(self, protocol: type[UsbI2cHost], addr: int, name: str, device_type: I2cDeviceType = I2cDeviceType.UNKNOWN, capabilities: I2cDeviceCapabilities | None = None):
        self.addr = addr
        self.protocol = protocol
        self.name = name
        self.device_type = device_type
        allowed_capabilities = get_i2c_device_default_capabilities(device_type)
        
        if capabilities is None:
            self.device_capabilites = allowed_capabilities
        else:
            if (capabilities & default_capabilities) != default_capabilities:
                missing = default_capabilities & ~capabilities
                logger.error(f"В capabilities для {device_type.name} отсутствуют обязательные флаги: {missing}")
                raise ValueError(f"Отсутствуют обязательные capabilities: {missing}")
            self.capabilities = capabilities
    
    def has_capability(self, cap: I2cDeviceCapabilities) -> bool:
        """Удобная проверка, поддерживает ли устройство нужную функцию."""
        return bool(self.capabilities & cap)
    
    def is_online(self) -> bool:
        """Проверяет, отвечает ли датчик на шине."""
        return self.protocol.ping_i2c_device(self.addr)




class LM74ADevice(I2cDevice):
    REG_TEMP = 0x00
    
    def __init__(self, protocol: type[UsbI2cHost], addr: int=0x48, name: str="LM74A", device_type: I2cDeviceType = I2cDeviceType.TEMPERATURE_SENSOR, capabilities: I2cDeviceCapabilities | None = None):
        super().__init__(protocol=protocol,addr=addr, name=name, device_type=device_type,capabilities=capabilities,)

    
    def get_temperature(self) -> float | None:
        """Читает 2 байта из регистра температуры и возвращает значение в °C."""
        raw = self.protocol.i2c_transmit(
            device_addr=self.addr,
            payload=bytes([self.REG_TEMP]),
            bytes_to_read=2,
        )
        if raw is None or len(raw) < 2:
            return None

        # Распаковываем 16-битное знаковое число (Big-Endian)
        # Для 11-битного формата (LM75A/LM74): сдвиг на 5 бит вправо, шаг 0.125 °C
        raw_val, = struct.unpack(">h", raw)
        return (raw_val >> 5) * 0.125
    
    
    
    