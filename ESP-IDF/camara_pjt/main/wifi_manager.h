#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief 初始化 WiFi AP+STA 共存模式
 *
 * AP 模式: 设备自身作为热点，供其他设备直连
 * STA 模式: 设备主动连接到指定路由器/手机热点
 */
void wifi_apsta_init(void);

/**
 * @brief 查询 STA 是否已连接到目标热点
 *
 * @return 已连接返回 true，未连接返回 false
 */
bool wifi_sta_is_connected(void);

#ifdef __cplusplus
}
#endif
