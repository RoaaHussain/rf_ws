#ifndef MY_BOT__ARDUINO_COMMS_HPP_
#define MY_BOT__ARDUINO_COMMS_HPP_

#include <sstream>
#include <libserial/SerialPort.h>
#include <iostream>
#include <exception>
#include <thread>
#include <chrono>

inline LibSerial::BaudRate convert_baud_rate(int baud_rate)
{
  switch (baud_rate)
  {
    case 1200: return LibSerial::BaudRate::BAUD_1200;
    case 9600: return LibSerial::BaudRate::BAUD_9600;
    case 19200: return LibSerial::BaudRate::BAUD_19200;
    case 38400: return LibSerial::BaudRate::BAUD_38400;
    case 57600: return LibSerial::BaudRate::BAUD_57600;
    case 115200: return LibSerial::BaudRate::BAUD_115200;
    default:
      std::cout << "Baud rate " << baud_rate << " not supported! Defaulting to 57600" << std::endl;
      return LibSerial::BaudRate::BAUD_57600;
  }
}

class ArduinoComms
{
public:
  ArduinoComms() = default;

  void connect(const std::string & serial_device, int32_t baud_rate, int32_t timeout_ms)
  {
    timeout_ms_ = timeout_ms;
    serial_conn_.Open(serial_device);
    serial_conn_.SetBaudRate(convert_baud_rate(baud_rate));
    std::this_thread::sleep_for(std::chrono::seconds(2));  // wait for Arduino auto-reset/boot after DTR
  }

  void disconnect() { serial_conn_.Close(); }
  bool connected() const { return serial_conn_.IsOpen(); }

  std::string send_msg(const std::string & msg_to_send, bool print_output = false)
  {
    if (!connected()) { return ""; }

    serial_conn_.FlushIOBuffers();
    serial_conn_.Write(msg_to_send);

    std::string response = "";
    try
    {
      serial_conn_.ReadLine(response, '\n', timeout_ms_);
    }
    catch (const LibSerial::ReadTimeout &)
    {
      std::cerr << "Serial ReadLine() timed out." << std::endl;
      return "";
    }
    catch (const std::exception & e)
    {
      std::cerr << "Serial ReadLine() error: " << e.what() << std::endl;
      return "";
    }

    if (print_output) { std::cout << "Sent: " << msg_to_send << " Recv: " << response << std::endl; }
    return response;
  }

  void send_empty_msg() { send_msg("\r"); }

  void reset_encoders() { send_msg("r\r"); }

  bool read_encoder_values(int & val_1, int & val_2)
  {
    std::string response = send_msg("e\r");
    if (response.empty()) { return false; }

    std::istringstream iss(response);
    int v1 = 0;
    int v2 = 0;
    if (!(iss >> v1 >> v2)) { return false; }

    val_1 = v1;
    val_2 = v2;
    return true;
  }

  void set_motor_values(int val_1, int val_2)
  {
    std::stringstream ss;
    ss << "m " << val_1 << " " << val_2 << "\r";
    send_msg(ss.str());
  }

  void set_pid_values(int k_p, int k_d, int k_i, int k_o)
  {
    std::stringstream ss;
    ss << "u " << k_p << ":" << k_d << ":" << k_i << ":" << k_o << "\r";
    send_msg(ss.str());
  }

private:
  LibSerial::SerialPort serial_conn_;
  int timeout_ms_;
};

#endif  // MY_BOT__ARDUINO_COMMS_HPP_