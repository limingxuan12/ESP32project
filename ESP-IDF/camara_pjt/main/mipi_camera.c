#include <stdio.h>
#include <inttypes.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_err.h"
#include "esp_heap_caps.h"
#include "esp_cache.h"
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "esp_cam_ctlr_csi.h"
#include "esp_cam_ctlr.h"
#include "driver/isp.h"
#include "esp_ldo_regulator.h"
#include "esp_cam_sensor.h"
#include "ov9281.h"
#include "esp_sccb_i2c.h"

#include "mipi_camera.h"

// TODO: 根据微雪开发板原理图，修改以下 I2C 引脚定义
#define CAM_I2C_SDA             (7)  // 替换成实际的 SDA 引脚
#define CAM_I2C_SCL             (8)  // 替换成实际的 SCL 引脚
#define CAM_I2C_PORT            I2C_NUM_0
#define CAM_MIPI_LANE_NUM       (2)  // OV9281 通常是双通道

static const char *TAG = "MIPI_CAM";

static esp_cam_ctlr_trans_t s_trans;
static void *s_frame_buffer = NULL;
static SemaphoreHandle_t s_frame_ready_sem = NULL;
static esp_cam_ctlr_handle_t s_cam_handle = NULL;

uint32_t cam_h_res = 0;
uint32_t cam_v_res = 0;

static bool s_camera_get_new_vb(esp_cam_ctlr_handle_t handle, esp_cam_ctlr_trans_t *trans, void *user_data)
{
    esp_cam_ctlr_trans_t *new_trans = (esp_cam_ctlr_trans_t *)user_data;
    trans->buffer = new_trans->buffer;
    trans->buflen = new_trans->buflen;
    return false;
}

static bool s_camera_get_finished_trans(esp_cam_ctlr_handle_t handle, esp_cam_ctlr_trans_t *trans, void *user_data)
{
    BaseType_t high_task_woken = pdFALSE;
    if (s_frame_ready_sem) {
        xSemaphoreGiveFromISR(s_frame_ready_sem, &high_task_woken);
    }
    return high_task_woken == pdTRUE;
}

static esp_err_t enable_mipi_phy_power(void)
{
    esp_ldo_channel_handle_t ldo_mipi_phy = NULL;
    esp_ldo_channel_config_t ldo_config = {
        .chan_id    = 3, 
        .voltage_mv = 2500,
    };
    esp_err_t ret = esp_ldo_acquire_channel(&ldo_config, &ldo_mipi_phy);
    if(ret != ESP_OK) {
        ESP_LOGE(TAG, "failed");
    }
    return ret;
}

static i2c_master_bus_handle_t init_camera_i2c(void)
{
    i2c_master_bus_config_t i2c_bus_config = {
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .i2c_port   = CAM_I2C_PORT,
        .scl_io_num = CAM_I2C_SCL,
        .sda_io_num = CAM_I2C_SDA,
        .glitch_ignore_cnt = 7,
        // 在 ESP32-P4-NANO 上，已经有额外的 I2C 上拉，无需启用内部上拉
        .flags.enable_internal_pullup = true,
    };
    i2c_master_bus_handle_t bus_handle;
    ESP_ERROR_CHECK(i2c_new_master_bus(&i2c_bus_config, &bus_handle));
    return bus_handle;
}

bool mipi_camera_init(void)
{
    enable_mipi_phy_power();
    vTaskDelay(pdMS_TO_TICKS(500)); // wait for board

    gpio_config_t io_conf = { .pin_bit_mask = (1ULL<<36) | (1ULL<<38), .mode = GPIO_MODE_OUTPUT };
    gpio_config(&io_conf);
    gpio_set_level(38, 0); // PWDN DVP uses 38
    gpio_set_level(36, 0); // RST DVP uses 36
    vTaskDelay(pdMS_TO_TICKS(20));
    gpio_set_level(36, 1); // RST HIGH
    vTaskDelay(pdMS_TO_TICKS(100));
    
    i2c_master_bus_handle_t i2c_bus_handle = init_camera_i2c();
    
    esp_sccb_io_handle_t sccb_handle;
    sccb_i2c_config_t sccb_config = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7,
        .device_address = 0x60, // OV9281
        .scl_speed_hz = 100000,
    };
    ESP_ERROR_CHECK(sccb_new_i2c_io(i2c_bus_handle, &sccb_config, &sccb_handle));

    esp_cam_sensor_config_t sensor_config = {
        .sccb_handle = sccb_handle,
        .reset_pin = -1,    
        .pwdn_pin = -1,     
        .xclk_pin = -1,
        .sensor_port = ESP_CAM_SENSOR_MIPI_CSI,
    };

    esp_cam_sensor_device_t *cam_dev = ov9281_detect(&sensor_config);
    if (cam_dev == NULL) {
        ESP_LOGE(TAG, "failed");
        return false;
    }
    
    // 查询传感器支持的格式列表，选择 1280x720 (index 1)
    esp_cam_sensor_format_array_t fmt_array = {0};
    ESP_ERROR_CHECK(esp_cam_sensor_query_format(cam_dev, &fmt_array));
    if (fmt_array.count < 2) {
        ESP_LOGE(TAG, "Expected at least 2 formats, got %lu", fmt_array.count);
        return false;
    };
    const esp_cam_sensor_format_t *target_fmt = &fmt_array.format_array[1]; // 1280x720@50fps
    ESP_LOGI(TAG, "Selecting format: %s (%dx%d)", target_fmt->name, target_fmt->width, target_fmt->height);
    ESP_ERROR_CHECK(esp_cam_sensor_set_format(cam_dev, target_fmt));

    esp_cam_sensor_format_t cam_format;
    ESP_ERROR_CHECK(esp_cam_sensor_get_format(cam_dev, &cam_format));
    
    // 导出实际分辨率给 main.c 等模块使用
    cam_h_res = cam_format.width;
    cam_v_res = cam_format.height;

    esp_cam_ctlr_csi_config_t csi_config = {
        .ctlr_id                = 0,
        .h_res                  = cam_format.width,
        .v_res                  = cam_format.height,
        .lane_bit_rate_mbps     = cam_format.mipi_info.mipi_clk / 1000000, 
        .input_data_color_type  = CAM_CTLR_COLOR_RAW8,
        .output_data_color_type = CAM_CTLR_COLOR_RAW8,
        .data_lane_num          = cam_format.mipi_info.lane_num,
        .byte_swap_en           = false,
        .queue_items            = 2,
    };
    ESP_ERROR_CHECK(esp_cam_new_csi_ctlr(&csi_config, &s_cam_handle));

    isp_proc_handle_t isp_proc = NULL;
    esp_isp_processor_cfg_t isp_config = {
        .clk_hz                = 80 * 1000 * 1000,
        .input_data_source     = ISP_INPUT_DATA_SOURCE_CSI,
        .input_data_color_type = ISP_COLOR_RAW8,
        .output_data_color_type = ISP_COLOR_RAW8,
        .has_line_start_packet = false,
        .has_line_end_packet   = false,
        .h_res                 = cam_format.width,
        .v_res                 = cam_format.height,
    };
    ESP_ERROR_CHECK(esp_isp_new_processor(&isp_config, &isp_proc));
    ESP_ERROR_CHECK(esp_isp_enable(isp_proc));

    s_frame_ready_sem = xSemaphoreCreateBinary();
    if (!s_frame_ready_sem) {
        ESP_LOGE(TAG, "Failed to create semaphore!");
        return false;
    }

    // ESP32-P4 CSI+ISP 输出 RAW8 为 1个 byte per pixel
    size_t frame_size = cam_format.width * cam_format.height * 1;
    s_frame_buffer = heap_caps_aligned_alloc(64, frame_size, MALLOC_CAP_SPIRAM);
    if (!s_frame_buffer) {
        ESP_LOGE(TAG, "Failed to allocate frame buffer!");
        return false;
    }
    s_trans.buffer = s_frame_buffer;
    s_trans.buflen = frame_size;

    esp_cam_ctlr_evt_cbs_t cbs = {
        .on_get_new_trans = s_camera_get_new_vb,
        .on_trans_finished = s_camera_get_finished_trans,
    };
    ESP_ERROR_CHECK(esp_cam_ctlr_register_event_callbacks(s_cam_handle, &cbs, &s_trans));

    ESP_ERROR_CHECK(esp_cam_ctlr_enable(s_cam_handle));
    ESP_ERROR_CHECK(esp_cam_ctlr_start(s_cam_handle));
    
    int stream_start = 1;
    ESP_ERROR_CHECK(esp_cam_sensor_ioctl(cam_dev, ESP_CAM_SENSOR_IOC_S_STREAM, &stream_start));

    ESP_LOGI(TAG, "MIPI CSI 相机流水线初始化完成");
    return true;
}

bool mipi_camera_get_frame(uint32_t timeout_ms, void **out_buffer, size_t *out_len)
{
    // 等待在 s_camera_get_finished_trans 中发出的信号量
    if (xSemaphoreTake(s_frame_ready_sem, pdMS_TO_TICKS(timeout_ms)) == pdTRUE) {
        // 确保读取的数据是从 PSRAM 缓存同步过来的
        esp_cache_msync((void *)s_trans.buffer, s_trans.buflen, ESP_CACHE_MSYNC_FLAG_DIR_M2C);
        
        if (out_buffer) *out_buffer = s_trans.buffer;
        if (out_len) *out_len = s_trans.buflen;
        
        return true;
    }
    return false;
}
