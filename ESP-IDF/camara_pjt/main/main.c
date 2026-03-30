#include <stdio.h>
#include <string.h>
#include <inttypes.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_err.h"
#include "mipi_camera.h"

// Wi-Fi 和 HTTP Server 所需头文件
#include "esp_event.h"
#include "nvs_flash.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "esp_http_server.h"

// 硬件 JPEG 编码器
#include "driver/jpeg_encode.h"
#include "esp_cache.h"
#include "esp_heap_caps.h"

static const char *TAG = "APP_MAIN";

// ====== Wi-Fi 配置 ======
#define AP_SSID      "ESP32-P4-Camera"
#define AP_PASS      "12345678"
#define AP_MAX_CONN  4
#define AP_CHANNEL   1

// ====== JPEG 编码器句柄与配置 ======
static jpeg_encoder_handle_t s_jpeg_handle = NULL;
static jpeg_encode_cfg_t s_jpeg_cfg;

// ====== HTTP 视频流边界常量 ======
#define PART_BOUNDARY "123456789000000000000987654321"
static const char* _STREAM_CONTENT_TYPE = "multipart/x-mixed-replace;boundary=" PART_BOUNDARY;
static const char* _STREAM_BOUNDARY = "\r\n--" PART_BOUNDARY "\r\n";
static const char* _STREAM_PART = "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";

static void wifi_ap_init(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    
    // 初始化 NVS 
    esp_err_t ret = nvs_flash_init();
    if (ret == ESP_ERR_NVS_NO_FREE_PAGES || ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(ret);

    esp_netif_create_default_wifi_ap();

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));

    wifi_config_t wifi_config = {
        .ap = {
            .ssid = AP_SSID,
            .ssid_len = strlen(AP_SSID),
            .channel = AP_CHANNEL,
            .password = AP_PASS,
            .max_connection = AP_MAX_CONN,
            .authmode = WIFI_AUTH_WPA2_PSK,
            .pmf_cfg = {
                .required = false,
            },
        },
    };
    if (strlen(AP_PASS) == 0) {
        wifi_config.ap.authmode = WIFI_AUTH_OPEN;
    }

    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_AP));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &wifi_config));
    ESP_ERROR_CHECK(esp_wifi_start());

    ESP_LOGI(TAG, "WiFi AP initialized. SSID:%s password:%s", AP_SSID, AP_PASS);
}

static void jpeg_encoder_init() 
{
    jpeg_encode_engine_cfg_t encode_eng_cfg = {
        .intr_priority = 0,
        .timeout_ms = 1000,
    };
    ESP_ERROR_CHECK(jpeg_new_encoder_engine(&encode_eng_cfg, &s_jpeg_handle));
    
    // 基础图像参数配置 (务必保证 width 是 16 的整数倍)
    memset(&s_jpeg_cfg, 0, sizeof(s_jpeg_cfg));
    s_jpeg_cfg.width = cam_h_res;
    s_jpeg_cfg.height = cam_v_res;
    s_jpeg_cfg.src_type = JPEG_ENCODE_IN_FORMAT_GRAY;
    s_jpeg_cfg.sub_sample = JPEG_DOWN_SAMPLING_GRAY;
    s_jpeg_cfg.image_quality = 60; // 适当降低质量提升速度并降低传输带宽
}

static esp_err_t mjpeg_stream_handler(httpd_req_t *req)
{
    esp_err_t res = ESP_OK;
    // 分配足够大的输出缓存，且大小向 64 字节对齐
    size_t out_buf_size = (cam_h_res * cam_v_res + 63) & ~63; 
    
    // 按 64-byte 对齐分配内存（满足 DMA 及 Cache 要求）
    uint8_t *_jpg_buf = (uint8_t *)heap_caps_aligned_alloc(64, out_buf_size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!_jpg_buf) {
        ESP_LOGE(TAG, "JPEG RAM allocation failed!");
        httpd_resp_send_500(req);
        return ESP_FAIL;
    }

    char part_buf[128];
    // 发送响应头
    res = httpd_resp_set_type(req, _STREAM_CONTENT_TYPE);
    if (res != ESP_OK) {
        free(_jpg_buf);
        return res;
    }
    
    // 持续拉取帧并推流
    while (true) {
        void *frame_buffer = NULL;
        size_t frame_len = 0;

        // 等待底层 DMA 完成数据获取
        if (mipi_camera_get_frame(1000, &frame_buffer, &frame_len)) {
            uint32_t out_size = 0;
            size_t pixel_count = cam_h_res * cam_v_res;

            // ESP32-P4 CSI/ISP RAW8 直接输出 8-bit 单纯灰度，无 16-bit 填充，直接编码即可
            esp_err_t enc_ret = jpeg_encoder_process(s_jpeg_handle,
                                                     &s_jpeg_cfg,
                                                     (uint8_t *)frame_buffer,
                                                     pixel_count,
                                                     _jpg_buf,
                                                     out_buf_size, 
                                                     &out_size);
                                       
            if (enc_ret == ESP_OK && out_size > 0) {
                // 注意：由于 jpeg_encoder_process 内部已由驱动处理了必要的 Cache 同步
                // 且其使用 CPU 写入了 JPEG 头部(FF D8)，如果此时在此处手动调用 M2C 会把 Header 从 Cache 中丢弃并用内存拉回随机垃圾(5A 59..)
                // 因此我们只需直接读取 _jpg_buf 即可。

                ESP_LOGI(TAG, "JPEG head: %02X %02X %02X %02X, tail: %02X %02X %02X %02X, size: %u", 
                         _jpg_buf[0], _jpg_buf[1], _jpg_buf[2], _jpg_buf[3], 
                         _jpg_buf[out_size-4], _jpg_buf[out_size-3], _jpg_buf[out_size-2], _jpg_buf[out_size-1], 
                         (unsigned int)out_size);
                
                // 1. 发送分隔符
                res = httpd_resp_send_chunk(req, _STREAM_BOUNDARY, strlen(_STREAM_BOUNDARY));
                if (res != ESP_OK) {
                    break;
                }

                // 2. 发送帧类型和大小信息
                size_t hlen = snprintf(part_buf, sizeof(part_buf), _STREAM_PART, (unsigned int)out_size);
                res = httpd_resp_send_chunk(req, part_buf, hlen);
                if (res != ESP_OK) {
                    break;
                }

                // 3. 发送实际的 JPEG 数据
                res = httpd_resp_send_chunk(req, (const char *)_jpg_buf, out_size);
                if (res != ESP_OK) {
                    break;
                }
            } else {
                ESP_LOGE(TAG, "JPEG Encoding failed. Error: %d", enc_ret);
            }
        } else {
            ESP_LOGW(TAG, "Camera capture timeout");
        }
    }

    ESP_LOGI(TAG, "Client disconnected or streaming interrupted");
    free(_jpg_buf);
    return res;
}

static void start_camera_server()
{
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();

    httpd_uri_t stream_uri = {
        .uri       = "/stream",
        .method    = HTTP_GET,
        .handler   = mjpeg_stream_handler,
        .user_ctx  = NULL
    };

    httpd_handle_t httpd_server = NULL;
    if (httpd_start(&httpd_server, &config) == ESP_OK) {
        httpd_register_uri_handler(httpd_server, &stream_uri);
        ESP_LOGI(TAG, "Camera HTTP Server started! Endpoint: http://192.168.4.1/stream");
    } else {
        ESP_LOGE(TAG, "Failed to start HTTP Server.");
    }
}

void app_main(void)
{
    ESP_LOGI(TAG, "Starting system initialization...");
    
    // 1. 启动 MIPI 摄像头
    ESP_LOGI(TAG, "--> Initialize MIPI Camera");
    if (!mipi_camera_init()) {
        ESP_LOGE(TAG, "Camera initialization failed. Halting.");
        while (1) {
            vTaskDelay(pdMS_TO_TICKS(1000));
        }
    }
    
    // 2. 初始化硬件 JPEG 编码器
    ESP_LOGI(TAG, "--> Initialize Hardware JPEG Encoder");
    jpeg_encoder_init();

    // 3. 初始化 WiFi 软热点
    ESP_LOGI(TAG, "--> Initialize WiFi AP via esp_wifi_remote/esp_hosted");
    wifi_ap_init();

    // 4. 启动 HTTP MJPEG 视频流服务
    ESP_LOGI(TAG, "--> Initialize HTTP Web Server");
    start_camera_server();

    // 主线程闲置或用于心跳打印
    while (1) {
        vTaskDelay(pdMS_TO_TICKS(10000));
    }
}
