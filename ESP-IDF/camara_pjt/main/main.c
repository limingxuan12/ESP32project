#include <stdio.h>
#include <string.h>
#include <inttypes.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_err.h"
#include "mipi_camera.h"
#include "wifi_manager.h"
#include "jpeg_encoder.h"



static const char *TAG = "APP_MAIN";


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

    // 3. 初始化 WiFi AP+STA 共存模式
    ESP_LOGI(TAG, "--> Initialize WiFi AP+STA mode");
    wifi_apsta_init();

    // 4. 启动 HTTP MJPEG 视频流服务
    ESP_LOGI(TAG, "--> Initialize HTTP Web Server");
    start_camera_server();

    // 主线程闲置或用于心跳打印
    while (1) {
        vTaskDelay(pdMS_TO_TICKS(10000));
    }
}
