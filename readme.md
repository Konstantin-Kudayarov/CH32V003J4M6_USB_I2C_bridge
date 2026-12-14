# CH32V003J4M6_USB_I2C_brige

A standalone USB HID to I2C bridge firmware for the **CH32V003** microcontroller.
Built on top of [ch32fun](https://github.com/cnlohr/ch32fun) and [rv003usb](https://github.com/cnlohr/rv003usb) by **cnlohr**, paired with software I2C (`SoftI2C`) to provide raw HID communication for I2C bus scanning and data transfers without external USB-to-UART/I2C bridge chips.

Use platform.io

## Hardware Setup & Wiring

1. **USB Interface (`usb_config.h`):** Connected to **Port C** pins **PC1**, **PC2**, and **PC4**.
2. **I2C Bus (`i2c.hpp`):** Connected to **Port A** pins **PA1** and **PA2** (initialized at 100 kHz Standard Mode).
3. **Auxiliary / Status Pins:** **PA2** and **PD6** are configured as 10 MHz push-pull outputs and pulled high at startup.

## How It Works

The firmware implements a custom packet protocol over 8-byte USB HID interrupt transfers (`EP1 IN` / `EP1 OUT`):

- **Packet Structure:** All requests and responses use fixed **8-byte** aligned headers (`USB_QueryHeader` and `USB_ResultHeader`).
- **Payloads:** Up to **32 bytes** of payload data can follow a header, automatically split across consecutive 8-byte USB packets.
- **Synchronization:** Uses memory barriers and volatile flags (`_tx_have_data`, `_rx_have_data`) with a 1000 ms timeout to safely pass packets between the USB interrupt callbacks and the main loop.

## Protocol Reference

### Commands (`USB_Command`)

| ID | Command | Description |
| :--- | :--- | :--- |
| `0x01` | `ECHO` | Echoes back the received payload to test the USB HID link. |
| `0x02` | `I2C_PING` | Checks if an I2C slave acknowledges its 7-bit address (`0x08`–`0x77`). Returns `0x01` if connected, `0x02` otherwise. |
| `0x03` | `I2C_TRANSMIT` | Performs a combined I2C write and/or read transaction (up to 32 bytes write, up to 32 bytes read). |

### Query Header (`8 bytes` — Host to Device)

| Offset | Field | Size | Description |
| :--- | :--- | :--- | :--- |
| `0` | `command` | 1 byte | Command ID (`0x01`–`0x03`). |
| `1` | `payloadSize` | 1 byte | Number of payload bytes following the header (`0`–`32`). |
| `2` | `i2cAddr` | 1 byte | Target 7-bit I2C device address (`0x08`–`0x77`). |
| `3` | `i2cWrite` | 1 byte | Write flag / parameter. |
| `4` | `i2cBytesToRead` | 1 byte | Number of bytes to read from the I2C slave (`0`–`32`). |
| `5..7` | `reserved` | 3 bytes | Padding bytes (zero-filled). |

### Result Header (`8 bytes` — Device to Host)

| Offset | Field | Size | Description |
| :--- | :--- | :--- | :--- |
| `0` | `result` | 1 byte | `0x80` (`SUCCESS`), `0x00` (`FAIL` / `UNKNOWN`). |
| `1` | `error` | 1 byte | Error code (see table below). |
| `2` | `payloadSize` | 1 byte | Number of payload bytes following the result header (`0`–`32`). |
| `3..7` | `reserved` | 5 bytes | Padding bytes (zero-filled). |

### Error Codes (`USB_ResultError`)

- `0` — `NO_ERROR`
- `1` — `RECIEVE_FAIL` (USB packet read timeout)
- `2` — `RECIEVE_BUSY`
- `3` — `WRONG_RESULT_PARAMS`
- `4` — `WRONG_RESULT_PAYLOAD_SIZE`
- `5` — `WRONG_QUERY_COMMAND`
- `6` — `WRONG_QUERY_PAYLOAD_SIZE` (Payload exceeds 32 bytes)
- `100` — `I2C_WRONG_ADDRESS` (Address outside `0x08`–`0x77`)
- `101` — `I2C_READ_BUFFER_TOO_BIG` (Read request > 32 bytes)
- `102` — `I2C_WRITE_BUFFER_TOO_BIG` (Write payload > 32 bytes)
- `103` — `I2C_COMMUNICATION_ERROR` (NACK or bus error during I2C transfer)

## Build & Usage

1. Build the firmware using the [ch32fun](https://github.com/cnlohr/ch32fun) toolchain (`rv003usb` + `i2c.hpp`).
2. Flash the compiled binary to your **CH32V003**.
3. On Linux, the device enumerates as `/dev/hidrawX`. Raw HID writes from Linux require a leading `0x00` Report ID byte followed by the 8-byte packet (9 bytes total per write).
