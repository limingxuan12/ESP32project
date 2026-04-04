#include <string.h>
#include "esp_log.h"
#include "esp_err.h"
#include "esp_event.h"
#include "esp_mac.h"
#include "nvs_flash.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "wifi_manager.h"

static const char *TAG = "WIFI_MGR";

// ====== Wi-Fi AP 配置（自身热点） ======
#define AP_SSID      "ESP32-P4-Camera"
#define AP_PASS      "12345678"
#define AP_MAX_CONN  4
#define AP_CHANNEL   1

// ====== Wi-Fi STA 配置（连接到路由器/手机热点） ======
#define STA_SSID     "vivo S12"
#define STA_PASS     "00000000"
#define STA_MAX_RETRY 5

static int s_retry_num = 0;
static bool s_sta_connected = false;

static void wifi_event_handler(void *arg, esp_event_base_t event_base,
                               int32_t event_id, void *event_data)
{
    if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_DISCONNECTED) {
        s_sta_connected = false;
        if (s_retry_num < STA_MAX_RETRY) {
            esp_wifi_connect();
            s_retry_num++;
            ESP_LOGI(TAG, "Retry connecting to [%s]... (%d/%d)", STA_SSID, s_retry_num, STA_MAX_RETRY);
        } else {
            ESP_LOGW(TAG, "Failed to connect to [%s] after %d retries. AP mode still available.",
                     STA_SSID, STA_MAX_RETRY);
        }
    } else if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_AP_STACONNECTED) {
        wifi_event_ap_staconnected_t *event = (wifi_event_ap_staconnected_t *)event_data;
        ESP_LOGI(TAG, "Station " MACSTR " joined AP, AID=%d", MAC2STR(event->mac), event->aid);
    } else if (event_base == IP_EVENT && event_id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *event = (ip_event_got_ip_t *)event_data;
        ESP_LOGI(TAG, "=== Connected to [%s], got IP: " IPSTR " ===",
                 STA_SSID, IP2STR(&event->ip_info.ip));
        ESP_LOGI(TAG, ">>> Stream also available at: http://" IPSTR "/stream <<<",
                 IP2STR(&event->ip_info.ip));
        s_retry_num = 0;
        s_sta_connected = true;
    }
}

void wifi_apsta_init(void)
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

    // 同时创建 AP 和 STA 网络接口
    esp_netif_create_default_wifi_ap();
    esp_netif_create_default_wifi_sta();

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));

    // 注册 Wi-Fi 和 IP 事件处理
    ESP_ERROR_CHECK(esp_event_handler_instance_register(WIFI_EVENT, ESP_EVENT_ANY_ID,
                                                        &wifi_event_handler, NULL, NULL));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP,
                                                        &wifi_event_handler, NULL, NULL));

    // --- AP 配置 ---
    wifi_config_t ap_config = {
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
        ap_config.ap.authmode = WIFI_AUTH_OPEN;
    }

    // --- STA 配置 ---
    wifi_config_t sta_config = {0};
    strcpy((char *)sta_config.sta.ssid, STA_SSID);
    strcpy((char *)sta_config.sta.password, STA_PASS);
    sta_config.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;

    // 设置 AP+STA 共存模式
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_APSTA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &ap_config));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &sta_config));
    ESP_ERROR_CHECK(esp_wifi_start());

    ESP_LOGI(TAG, "WiFi AP+STA initialized.");
    ESP_LOGI(TAG, "  AP  -> SSID: %s, Password: %s", AP_SSID, AP_PASS);
    ESP_LOGI(TAG, "  STA -> Connecting to: %s", STA_SSID);
}

bool wifi_sta_is_connected(void)
{
    return s_sta_connected;
}
