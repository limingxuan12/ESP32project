#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief 进行jpeg解码初始化
 *
 */
void jpeg_encoder_init(void);

/**
 * @brief 开启视频流服务
 *
 */
void start_camera_server(void);
#ifdef __cplusplus
}
#endif