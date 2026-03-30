import cv2
import numpy as np
from pyzbar.pyzbar import decode, ZBarSymbol
import re

def process_frame(frame, ocr_wrapper=None):
    """
    处理单帧图像：
    1. 形态学变换定位条形码区域
    2. zbar 解码
    3. ROI 映射与 OCR 识别
    4. 在 frame 上绘制结果
    
    返回:
    - processed_frame: 处理后的图像（其实就是传入的 frame，但在上面画了框）
    - detections: 识别到的结果列表 [{'type':..., 'data':...}]
    """
    
    detected_results = []
    potential_regions = [] # 存储形态学找到的候选区域 (box points 对)

    # =========================================================
    # 第一阶段：形态学定位 
    # =========================================================
    try:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # 1.高斯平滑
        blur = cv2.GaussianBlur(gray, (5, 5), 0)

        # 2.计算梯度 (Sobel算子)，只要水平方向的梯度 (通过 dx=1, dy=0)
        gradX = cv2.Sobel(blur, ddepth=cv2.CV_32F, dx=1, dy=0, ksize=-1)
        gradY = cv2.Sobel(blur, ddepth=cv2.CV_32F, dx=0, dy=1, ksize=-1)
        
        # 减去y方向梯度，保留纯水平高频信号
        gradient = cv2.subtract(gradX, gradY)
        gradient = cv2.convertScaleAbs(gradient)

        # 3.去噪 (再次模糊)
        blurred = cv2.blur(gradient, (9, 9))
        
        # 4.二值化
        (_, thresh) = cv2.threshold(blurred, 225, 255, cv2.THRESH_BINARY) 

        # 5.闭运算 (填充条形码内部缝隙)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (21, 7))
        closed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel)

        # 6.腐蚀和膨胀 (去除孤立噪点，修整形状)
        closed = cv2.erode(closed, None, iterations=4)
        closed = cv2.dilate(closed, None, iterations=4)

        # 7.寻找轮廓
        cnts, _ = cv2.findContours(closed.copy(), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        
        # 过滤掉太小的轮廓
        for c in cnts:
            # 计算旋转矩形
            rect = cv2.minAreaRect(c)
            box = cv2.boxPoints(rect) 
            box = np.int32(box) 

            # 面积过滤
            area = cv2.contourArea(c)
            if area > 1000: # 面积阈值，太小的噪点不要
                potential_regions.append(box)
                # 先画个蓝色的框，表示"疑似条形码"
                cv2.drawContours(frame, [box], -1, (255, 0, 0), 2)

    except Exception as e:
        print(f"Morphology Error: {e}")

    # =========================================================
    # 第二阶段：zbar 解码 (获取内容)
    # =========================================================
    
    decoded_objects = []
    # 定义需要识别的码制
    symbols = [
        ZBarSymbol.QRCODE,
        ZBarSymbol.CODE128, 
        ZBarSymbol.CODE39,
        ZBarSymbol.EAN13,
        ZBarSymbol.EAN8,
        ZBarSymbol.UPCA,
        ZBarSymbol.UPCE,
        ZBarSymbol.I25
    ]
    
    # 图像预处理流水线
    images_to_try = [gray]
    # 简单的自适应二值化
    thresh_gauss = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 21, 5)
    images_to_try.append(thresh_gauss)

    for img in images_to_try:
        objs = decode(img, symbols=symbols)
        if objs:
            decoded_objects = objs
            break

    try:
        for obj in decoded_objects:
            code_data = obj.data.decode("utf-8")
            code_type = obj.type
            
            detected_results.append({'type': code_type, 'data': code_data})
            
            final_x, final_y, final_w, final_h = 0, 0, 0, 0
            
            # 在图像上画框
            if obj.type == 'QRCODE':
                    # 二维码通常 polygon 比较准
                    pts = np.array([obj.polygon], np.int32)
                    pts = pts.reshape((-1, 1, 2))
                    cv2.polylines(frame, [pts], True, (0, 255, 0), 3)
                    
                    x, y, w, h = obj.rect
                    final_x, final_y, final_w, final_h = x, y, w, h
            else:
                    # 一维条形码逻辑优化：
                    zbar_x, zbar_y, zbar_w, zbar_h = obj.rect
                    zbar_center = (zbar_x + zbar_w / 2.0, zbar_y + zbar_h / 2.0)
                    
                    matched_box = None
                    # 遍历所有形态学候选框，检查 ZBar 中心点是否在框内
                    for poly_box in potential_regions:
                        if cv2.pointPolygonTest(poly_box, zbar_center, False) >= 0:
                            matched_box = poly_box
                            break
                    
                    if matched_box is not None:
                        # 命中了形态学框！使用这个完美的框来显示和计算 OCR
                        cv2.drawContours(frame, [matched_box], -1, (0, 255, 0), 3) # 绿色表示解码成功
                        # 获取该旋转矩形的正外接矩形，用于后续 OCR 坐标计算
                        final_x, final_y, final_w, final_h = cv2.boundingRect(matched_box)
                    else:
                        # 未命中 (形态学可能漏检)，回退到 ZBar 原始框
                        final_x, final_y, final_w, final_h = zbar_x, zbar_y, zbar_w, zbar_h
                        if final_h < 10: 
                            final_h = 50 # 强制给一个可视高度
                            final_y = max(0, final_y - 25) # 居中扩展
                        
                        cv2.rectangle(frame, (final_x, final_y), (final_x + final_w, final_y + final_h), (0, 255, 0), 2)
                    
                    
                    # --- OCR 数字校验 (针对下方文字) ---
                    if ocr_wrapper and ocr_wrapper.is_available(): 
                        try:
                            # 1. 定义感兴趣区域 (ROI)：条码下方区域
                            roi_h = max(20, int(final_h * 0.6))
                            roi_y = final_y + final_h
                            
                            img_h, img_w = frame.shape[:2]
                            
                            # 严格的边界检查和截取
                            if roi_y < img_h:
                                y_end = min(roi_y + roi_h, img_h)
                                x_start = max(0, final_x)
                                x_end = min(final_x + final_w, img_w)
                                
                                if (y_end > roi_y) and (x_end > x_start):
                                    # 截取 ROI (使用彩色图，并保留灰度用于模糊检测)
                                    roi = frame[roi_y:y_end, x_start:x_end]
                                    roi_gray = gray[roi_y:y_end, x_start:x_end]
                                    
                                    if roi.size > 0:
                                        # 2. 模糊度检测
                                        variance = cv2.Laplacian(roi_gray, cv2.CV_64F).var()
                                        is_blurry = variance < 50 
                                        
                                        # 3. 执行 PaddleOCR
                                        ocr_text = ocr_wrapper.recognize_text(roi)
                                        
                                        # 5. 结果校验
                                        ocr_clean = re.sub(r'\s+', '', ocr_text)
                                        code_clean = re.sub(r'\s+', '', code_data)
                                        
                                        is_valid_len = len(code_clean) > 0
                                        is_match = (ocr_clean == code_clean) and is_valid_len
                                        
                                        # 设置显示颜色和文字
                                        if is_match and not is_blurry:
                                            status_color = (0, 255, 0) # 绿色: 完美
                                            status_text = "OCR: MATCH"
                                        elif is_match and is_blurry:
                                            status_color = (0, 255, 255) 
                                            status_text = f"OCR: MATCH(Blur {int(variance)})"
                                        elif is_blurry:
                                            status_color = (0, 165, 255) # 橙色
                                            status_text = f"OCR: BLURry ({int(variance)})"
                                        else:
                                            status_color = (0, 0, 255) # 红色
                                            status_text = f"OCR ERR: {ocr_clean}"

                                        if is_valid_len: 
                                            # 在条码下方绘制 ROI 框和结果
                                            cv2.rectangle(frame, (x_start, roi_y), (x_end, y_end), (255, 255, 0), 1)
                                            cv2.putText(frame, status_text, (x_start, y_end + 20),
                                                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, status_color, 2)
                                        
                        except Exception as e:
                            print(f"OCR Process Error: {e}")

            # 显示解码数据
            text = f"{code_type}: {code_data}"
            text_y = final_y - 10 if final_y > 20 else final_y + 20
            cv2.putText(frame, text, (final_x, text_y),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
                
    except Exception as e:
        print(f"Recognition Error: {e}")

    return frame, detected_results
