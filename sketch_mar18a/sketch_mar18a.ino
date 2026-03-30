/*
 * ESP32-S3 Camera Passthrough (Image Transmission & Control)
 * 功能：
 * 1. WiFi: 提供 HTTP 视频流 (MJPEG) 和 REST API 控制
 * 2. Serial/USB: 提供串口指令控制和十六进制图片传输
 * 3. 硬件控制: 补光灯/LED 控制
 * 
 * 适用于: ESP32-S3 CAM 开发板 (配置为 ESP32S3_EYE)
 */

#include <Arduino.h>
#include "esp_camera.h"
#include <WiFi.h>
#include "esp_http_server.h"

// ==========================================
// 1. 用户配置区域 (根据实际情况修改)
// ==========================================

// WiFi 配置
const char* ssid = "vivo S12";
const char* password = "00000000";

// 补光灯引脚定义 (请根据您的开发板原理图确认)
// ESP32-S3 Freenove通常是 48 或 2, ESP32-CAM通常是 4
#define LAMP_PIN 2   

// ==========================================
// 2. 摄像头引脚定义 (保持您原有的配置)
// ==========================================
#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 15
#define SIOD_GPIO_NUM 4
#define SIOC_GPIO_NUM 5

#define Y9_GPIO_NUM 16
#define Y8_GPIO_NUM 17
#define Y7_GPIO_NUM 18
#define Y6_GPIO_NUM 12
#define Y5_GPIO_NUM 10
#define Y4_GPIO_NUM 8
#define Y3_GPIO_NUM 9
#define Y2_GPIO_NUM 11

#define VSYNC_GPIO_NUM 6
#define HREF_GPIO_NUM 7
#define PCLK_GPIO_NUM 13

// ==========================================
// 3. 全局变量
// ==========================================
httpd_handle_t stream_httpd = NULL;
httpd_handle_t camera_httpd = NULL;

// ==========================================
// 4. 功能函数: 摄像头初始化
// ==========================================
bool initCamera() {
  camera_config_t config;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.frame_size = FRAMESIZE_SVGA; // 分辨率 SVGA (800x600), 可根据需要调整
  config.pixel_format = PIXFORMAT_JPEG; // 传输 JPEG 格式
  config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
  config.fb_location = CAMERA_FB_IN_PSRAM;
  config.jpeg_quality = 12; // 0-63, 越小质量越高，建议 10-15
  config.fb_count = 2;

  // 初始化摄像头
  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("摄像头初始化失败, 错误码: 0x%x\n", err);
    return false;
  }
  return true;
}

// ==========================================
// 5. 功能函数: 灯光控制
// ==========================================
void setLamp(bool on) {
  digitalWrite(LAMP_PIN, on ? HIGH : LOW); // 根据电路可能需要改为 LOW 亮 HIGH 灭
  Serial.printf("Lamp: %s\n", on ? "ON" : "OFF");
}

// ==========================================
// 6. 网络服务 (HTTP Server)
// ==========================================

// 处理单张图片请求 (GET /capture)
esp_err_t capture_handler(httpd_req_t *req) {
  camera_fb_t * fb = NULL;
  esp_err_t res = ESP_OK;

  setLamp(true); // 拍照时自动开灯 (可选)
  // 稍微延时让自动曝光适应光线
  // vTaskDelay(100 / portTICK_PERIOD_MS); 
  
  fb = esp_camera_fb_get();
  if (!fb) {
    Serial.println("获取帧失败");
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }
  
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Content-Disposition", "inline; filename=capture.jpg");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");

  res = httpd_resp_send(req, (const char *)fb->buf, fb->len);
  esp_camera_fb_return(fb);
  
  // setLamp(false); // 拍完关灯
  
  return res;
}

// 处理控制请求 (GET /control?cmd=on)
esp_err_t control_handler(httpd_req_t *req) {
  char buf[32];
  if (httpd_req_get_url_query_str(req, buf, sizeof(buf)) == ESP_OK) {
    char value[10];
    if (httpd_query_key_value(buf, "cmd", value, sizeof(value)) == ESP_OK) {
      if (strcmp(value, "on") == 0) setLamp(true);
      else if (strcmp(value, "off") == 0) setLamp(false);
    }
  }
  httpd_resp_send(req, "OK", 2);
  return ESP_OK;
}

// 处理视频流请求 (GET /stream)
esp_err_t stream_handler(httpd_req_t *req) {
  camera_fb_t * fb = NULL;
  esp_err_t res = ESP_OK;
  size_t _jpg_buf_len = 0;
  uint8_t * _jpg_buf = NULL;
  char * part_buf[64];

  httpd_resp_set_type(req, "multipart/x-mixed-replace;boundary=frame");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");

  while(true) {
    fb = esp_camera_fb_get();
    if (!fb) {
      Serial.println("获取流帧失败");
      res = ESP_FAIL;
    } else {
      _jpg_buf_len = fb->len;
      _jpg_buf = fb->buf;
    }

    if(res == ESP_OK) {
      size_t hlen = snprintf((char *)part_buf, 64, "\r\n--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n", _jpg_buf_len);
      res = httpd_resp_send_chunk(req, (const char *)part_buf, hlen);
    }
    if(res == ESP_OK) {
      res = httpd_resp_send_chunk(req, (const char *)_jpg_buf, _jpg_buf_len);
    }
    if(fb){
      esp_camera_fb_return(fb);
      fb = NULL;
      _jpg_buf = NULL;
    } else if(_jpg_buf){
      free(_jpg_buf);
      _jpg_buf = NULL;
    }
    if(res != ESP_OK){
      break;
    }
  }
  return res;
}

void startCameraServer() {
  httpd_config_t config = HTTPD_DEFAULT_CONFIG();
  config.server_port = 80;

  httpd_uri_t index_uri = {
    .uri       = "/",
    .method    = HTTP_GET,
    .handler   = capture_handler, // 默认访问IP也是抓图
    .user_ctx  = NULL
  };
  httpd_uri_t capture_uri = {
    .uri       = "/capture",
    .method    = HTTP_GET,
    .handler   = capture_handler,
    .user_ctx  = NULL
  };
  httpd_uri_t stream_uri = {
    .uri       = "/stream",
    .method    = HTTP_GET,
    .handler   = stream_handler,
    .user_ctx  = NULL
  };
  httpd_uri_t control_uri = {
    .uri       = "/control",
    .method    = HTTP_GET,
    .handler   = control_handler,
    .user_ctx  = NULL
  };

  if (httpd_start(&camera_httpd, &config) == ESP_OK) {
    httpd_register_uri_handler(camera_httpd, &index_uri);
    httpd_register_uri_handler(camera_httpd, &capture_uri);
    httpd_register_uri_handler(camera_httpd, &stream_uri);
    httpd_register_uri_handler(camera_httpd, &control_uri);
    Serial.println("HTTP Server 已启动");
    Serial.printf("视频流地址: http://%s/stream\n", WiFi.localIP().toString().c_str());
    Serial.printf("控制命令: http://%s/control?cmd=on (或 off)\n", WiFi.localIP().toString().c_str());
  }
}

// ==========================================
// 7. 串口协议处理 (USB/UART)
// ==========================================
void handleSerialCommand() {
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    
    if (cmd == "L1") {
      setLamp(true);
      Serial.println("OK:LAMP_ON");
    } 
    else if (cmd == "L0") {
      setLamp(false);
      Serial.println("OK:LAMP_OFF");
    }
    else if (cmd == "G") { // Get Image
      camera_fb_t * fb = esp_camera_fb_get();
      if (!fb) {
        Serial.println("ERR:CAM_FAIL");
        return;
      }
      
      // 可以在这里发送二进制数据
      // 简单的协议头，告诉上位机图片大小
      Serial.printf("IMG:%u\n", fb->len); 
      // 发送纯二进制数据
      Serial.write(fb->buf, fb->len);
      // 发送结束符(可选，视上位机协议而定)
      // Serial.println("\nEND");
      
      esp_camera_fb_return(fb);
    }
    else if (cmd.length() > 0) {
       Serial.println("UNKNOWN_CMD");
    }
  }
}

// ==========================================
// 主程序
// ==========================================
void setup() {
  Serial.begin(115200);
  Serial.setDebugOutput(true);
  Serial.println();

  // 1. 初始化 LED 引脚
  pinMode(LAMP_PIN, OUTPUT);
  setLamp(false);

  // 2. 初始化摄像头
  if (!initCamera()) {
    Serial.println("摄像头初始化失败，停止运行。");
    while(1) delay(1000);
  }

  // 3. 初始化 WiFi
  WiFi.begin(ssid, password);
  Serial.print("正在连接 WiFi");
  int wifi_timeout = 0;
  while (WiFi.status() != WL_CONNECTED && wifi_timeout < 20) {
    delay(500);
    Serial.print(".");
    wifi_timeout++;
  }
  
  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("");
    Serial.println("WiFi 已连接");
    Serial.print("IP 地址: ");
    Serial.println(WiFi.localIP());
    // 4. 启动网络服务
    startCameraServer();
  } else {
    Serial.println("\nWiFi 连接超时，仅通过串口工作");
  }

  Serial.println("系统就绪。");
  Serial.println("串口指令示例: L1 (开灯), L0 (关灯), G (获取图片二进制)");
}

void loop() {
  // 检查串口命令
  handleSerialCommand();
  
  // 对于 WebServer，esp_http_server 在后台 FreeRTOS 任务中运行，这里不需要 loop 处理
  delay(10); 
}