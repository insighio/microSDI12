from machine import Pin
from machine import UART
import utime
import re


class SDI12:
    def __init__(self, pin_txd, pin_rxd, pin_direction=None, uart_bus_id=1):
        self.pin_txd = pin_txd
        self.pin_rxd = pin_rxd
        self.pin_dir = pin_direction
        self.uart = None
        self.uart_bus_id = uart_bus_id
        self.char_wait_duration_us = 8333
        self.enable_wait_after_uart_write = True
        self.dual_direction_pins = False
        self.pin_drv = None
        self.pin_rcv = None
        self.pin_drv_tx_val = 1
        self.pin_rcv_tx_val = 1
        self.pin_drv_rx_val = 0
        self.pin_rcv_rx_val = 0
        self.delay_ms_after_send = None
        self.data_levels_inverted = False
        self.enable_debug_print = True
        self.remove_echo_from_response = False
        self.inverted_flag = 0
        self.sleep_period_us_before_write = 0
        self.sleep_period_us_after_write = 0
        self.write_wait_extra_characters = 0
        self.break_level_multiplier = 2
        self.mark_level_multiplier = 1.5
        self._watchdog_reset = None
        self._next_watchdog_reset = None
        self._watchdog_reset_period_ms = 5000
        self._response_regex = r"\d([+-]\d+(\.\d+)?)+"
        if self.pin_dir:
            self.p_dir = Pin(self.pin_dir, mode=Pin.OUT)
        else:
            self.p_dir = None
        self._initialize_uart()

    def _initialize_uart(self):
        self.inverted_flag = UART.INV_TX | UART.INV_RX if self.data_levels_inverted else 0
        # inverted_flag = 0
        self.uart = UART(
            self.uart_bus_id,
            baudrate=1200,
            bits=7,
            parity=0,
            stop=1,
            tx=self.pin_txd,
            rx=self.pin_rxd,
            timeout_char=75,
            invert=self.inverted_flag,
        )

    def set_dual_direction_pins(self, pin_drv, pin_rcv, pin_drv_tx_val=1, pin_rcv_tx_val=1, pin_drv_rx_val=0, pin_rcv_rx_val=0):
        self.pin_drv = pin_drv
        self.pin_rcv = pin_rcv
        self.pin_drv_tx_val = pin_drv_tx_val
        self.pin_rcv_tx_val = pin_rcv_tx_val
        self.pin_drv_rx_val = pin_drv_rx_val
        self.pin_rcv_rx_val = pin_rcv_rx_val
        self.dual_direction_pins = True
        self.p_drv = Pin(self.pin_drv, mode=Pin.OUT)
        self.p_rcv = Pin(self.pin_rcv, mode=Pin.OUT)

    def set_data_levels_inverted(self, inverted):
        self.data_levels_inverted = inverted
        self._initialize_uart()

    def set_debug_print(self, enable_print):
        self.enable_debug_print = enable_print

    def set_remove_echo_from_response(self, remove_echo):
        self.remove_echo_from_response = remove_echo

    def wait_after_each_send(self, delay_ms):
        self.delay_ms_after_send = delay_ms

    def set_watchdog_reset(self, watchdog_reset, period_ms=5000):
        self._watchdog_reset = watchdog_reset
        self._next_watchdog_reset = utime.ticks_ms()
        self._watchdog_reset_period_ms = period_ms

    def _feed_watchdog_if_due(self):
        if self._watchdog_reset is None:
            return

        now = utime.ticks_ms()
        if self._next_watchdog_reset is None or utime.ticks_diff(now, self._next_watchdog_reset) >= 0:
            self._watchdog_reset()
            self._next_watchdog_reset = utime.ticks_add(now, self._watchdog_reset_period_ms)

    def set_timing_params(self, char_wait_duration_us):
        self.char_wait_duration_us = char_wait_duration_us

    def set_wait_after_uart_write(self, wait_enabled):
        self.enable_wait_after_uart_write = wait_enabled

    def log(self, msg):
        if self.enable_debug_print:
            print(msg)

    def _send(self, cmd, timeout_ms=2500, termination_line=None):
        self.p_tx = Pin(self.pin_txd, mode=Pin.OUT)

        self.p_tx.value(1 if self.data_levels_inverted else 0)  # BREAK level
        if self.p_dir:
            self.p_dir.value(1)  # set output dir
        elif self.dual_direction_pins:
            self.p_drv.value(self.pin_drv_tx_val)
            self.p_rcv.value(self.pin_rcv_tx_val)
        utime.sleep_us(int(self.char_wait_duration_us * self.break_level_multiplier))  # send BREAK

        self.p_tx.value(0 if self.data_levels_inverted else 1)  # MARK level
        utime.sleep_us(int(self.char_wait_duration_us * self.mark_level_multiplier))  # MARK

        self.uart.init(
            baudrate=1200, bits=7, parity=0, stop=1, tx=self.pin_txd, rx=self.pin_rxd, timeout_char=75, invert=self.inverted_flag
        )

        self.log("SDI12 > [" + cmd + "]")
        if self.sleep_period_us_before_write > 0:
            utime.sleep_us(self.sleep_period_us_before_write)
        self.uart.write(cmd)  # send command

        if self.enable_wait_after_uart_write:
            utime.sleep_us(
                self.char_wait_duration_us * (len(cmd) + self.write_wait_extra_characters)
            )  # wait to send command (byte time * command length)

        if self.p_dir:
            self.p_dir.value(0)  # output set to read
        elif self.dual_direction_pins:
            self.p_drv.value(self.pin_drv_rx_val)  # set driver pin to receive
            self.p_rcv.value(self.pin_rcv_rx_val)

        if self.sleep_period_us_after_write > 0:
            utime.sleep_us(self.sleep_period_us_after_write)

        timeout_timestamp = utime.ticks_add(utime.ticks_ms(), timeout_ms)
        line = ""
        while True:
            self._feed_watchdog_if_due()
            remaining_bytes = self.uart.any()
            if utime.ticks_diff(utime.ticks_ms(), timeout_timestamp) >= 0:
                break

            if remaining_bytes > 0:
                line_cur = self.uart.readline()
                if line_cur:
                    try:
                        line_cur = line_cur.decode("utf-8").strip("\r\n\x00")
                        if self.remove_echo_from_response and line_cur == cmd.strip("\r\n\x00"):
                            self.log(" < (echo) [" + line_cur + "]")
                            continue
                        line += "\n" + line_cur
                        self.log(" < [" + line_cur + "]")
                        if termination_line is not None:
                            if line_cur == termination_line:
                                break
                        else:
                            # print("waiting")
                            break
                    except:
                        self.log("! " + str(line))
            utime.sleep_ms(1)

        self.p_tx.value(0 if self.data_levels_inverted else 1)  # non - BREAK level
        if self.p_dir:
            self.p_dir.value(1)  # set output dir
        elif self.dual_direction_pins:
            self.p_drv.value(self.pin_drv_tx_val)
            self.p_rcv.value(self.pin_rcv_tx_val)

        if self.delay_ms_after_send:
            utime.sleep_ms(self.delay_ms_after_send)

        res = line.strip("\r\n\x00") if line != "" else None
        return res

    def is_active(self, address):
        ack_act_cmd_resp = self._send(address + "!")
        return ack_act_cmd_resp == address

    def get_sensor_info(self, address):
        manufacturer = None
        model = None
        id_cmd_resp = self._send(address + "I!")
        if id_cmd_resp and len(id_cmd_resp) >= 17:
            manufacturer = id_cmd_resp[3:11].strip("\r\n\x00")
            model = id_cmd_resp[11:17].strip("\r\n\x00")
        return (manufacturer, model)

    def get_sensor_info_ex(self, address):
        manufacturer = None
        model = None
        version = None
        extra_info = None
        id_cmd_resp = self._send(address + "I!")
        if id_cmd_resp and len(id_cmd_resp) > 20:
            manufacturer = id_cmd_resp[3:11].strip("\r\n\x00")
            model = id_cmd_resp[11:17].strip("\r\n\x00")
            version = id_cmd_resp[17:20].strip("\r\n\x00")
            extra_info = id_cmd_resp[20:].strip("\r\n\x00")
        return (manufacturer, model, version, extra_info)

    def get_measurement(self, address, measurement_name="M", number_of_measurements_digit_count=1, force_wait_period=False):
        values = None

        # deprecation of number_of_measurements_digit_count parameter
        # it is now calculated from the response

        # Request
        meas_cmd_resp = self._send(address + measurement_name + "!")
        if not meas_cmd_resp:
            return None

        # if command is not withing the SDI12 specs and returns measurement response immediately
        if re.match(self._response_regex, meas_cmd_resp):
            return self._measurement_to_array(meas_cmd_resp)

        # else if the command follows the SDI12 specs
        if len(meas_cmd_resp) <= 4:
            return None
        seconds_to_wait_max = int(meas_cmd_resp[1:4].strip("\r\n\x00"))
        number_of_measurements = -1
        try:
            number_of_measurements = int(meas_cmd_resp[4:])
        except Exception as e:
            print(
                "error converting 'number of measurements' to int value: {}, stripped: {}".format(
                    meas_cmd_resp[4:], meas_cmd_resp[4:].strip("\r\n\x00")
                )
            )

        if number_of_measurements < 0:
            try:
                number_of_measurements = int(re.sub("\n.*", "", meas_cmd_resp[4:]))
            except Exception as e:
                print("error converting to int value: {}, stripped: {}".format(meas_cmd_resp[4:], meas_cmd_resp[4:].strip("\r\n\x00")))

        timeout = utime.ticks_ms() + seconds_to_wait_max * 1000
        pending_bytes = self.uart.any()
        while utime.ticks_ms() < timeout and (force_wait_period or pending_bytes == 0):
            self._feed_watchdog_if_due()
            pending_bytes = self.uart.any()
            if pending_bytes > 0:
                try:
                    line = self.uart.readline()
                    self.log(" <~ [" + line.decode("utf-8").strip("\r\n\x00") + "]")
                except:
                    self.log(" <~! [" + str(line) + "]")
                if not force_wait_period:
                    break
            utime.sleep_ms(10)

        i = 0
        values_read = 0
        values = []
        max_i = 9  # safety measure in case the sensor is unresponsive
        while values_read < number_of_measurements and i < max_i:
            retry_count = 0
            max_retries = 5
            while retry_count < max_retries:
                self._feed_watchdog_if_due()
                resp = self._send(address + "D" + str(i) + "!")
                if resp is not None and resp.strip("\r\n\x00"):
                    break
                retry_count += 1
                self.log("Warning: No response received for D{} command. Retrying... (Attempt {}/{})".format(i, retry_count, max_retries))
                utime.sleep_ms(500)

            if resp is None:
                self.log("Error: No response received for D{} command after {} attempts.".format(i, max_retries))
                break
            values = values + self._measurement_to_array(resp)
            values_read = len(values)
            i += 1

        if values_read < number_of_measurements:
            self.log("Warning: Expected {} measurements, but only received {}.".format(number_of_measurements, values_read))
            return None

        return values

    def _measurement_to_array(self, measurement_response):
        values = []
        try:
            # start from index 1 since response[0] is the address
            i = 1
            while i < len(measurement_response):
                c = measurement_response[i]
                if c == "-":
                    values.append(c)
                elif c == "+":
                    values.append("")
                else:
                    values[-1] += c
                i += 1
        except Exception as e:
            self.log("Error processing generic sdi response: [{}]".format(measurement_response))
            self.log(str(e))
        return values

    def close(self):
        if self.dual_direction_pins:
            try:
                self.p_drv.value(0)
                self.p_rcv.value(1)
            except:
                pass

        if self.uart:
            self.uart.deinit()
