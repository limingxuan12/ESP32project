#pragma once

#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

// 导出系统真实解析出的摄像头宽高
extern uint32_t cam_h_res;
extern uint32_t cam_v_res;

/**
 * @brief 初始化 MIPI CSI 摄像头流水线 (包含 I2C/Sensor/CSI/ISP)
 * 
 * @return 成功返回 true，失败返回 false
 */
bool mipi_camera_init(void);

/**
 * @brief 等待并获取一帧画面数据
 * 
 * @param timeout_ms 超时时间(毫秒)
 * @param out_buffer 用于接收画面缓存指针的地址
 * @param out_len 用于接收画面字节长度的地址
 * @return 成功获取返回 true，发生超时则返回 false
 */
bool mipi_camera_get_frame(uint32_t timeout_ms, void **out_buffer, size_t *out_len);

#ifdef __cplusplus
}
#endif
