try:
    from paddleocr import PaddleOCR
    import os
    # 禁用 PaddleOCR 的模型源检查，加快启动
    os.environ['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK'] = 'True'
except ImportError:
    PaddleOCR = None
    print("PaddleOCR module not found.")

class OCREngineWrapper:
    def __init__(self):
        self.engine = None
        if PaddleOCR:
            try:
                #设置为官方推荐的 PP-OCRv5_mobile 模型配置，兼顾速度和准确率
                self.engine = PaddleOCR(
                    text_detection_model_name="PP-OCRv5_mobile_det",
                    text_recognition_model_name="PP-OCRv5_mobile_rec",
                    use_doc_orientation_classify=False,
                    use_doc_unwarping=False,
                    use_textline_orientation=False
                    ) # 更换 PP-OCRv5_mobile 模型

            except Exception as e:
                print(f"PaddleOCR init failed: {e}")
                self.engine = None
    
    def is_available(self):
        return self.engine is not None

    def recognize_text(self, roi_img):
        """
        对给定的 ROI 图像进行 OCR 识别，返回识别到的文本字符串。
        """
        if not self.engine:
            return ""

        ocr_text = ""
        try:
            # predict 可能返回生成器，转换为列表方便处理
            ocr_results = list(self.engine.predict(roi_img))
            
            if ocr_results:
                for res in ocr_results:
                    # 尝试属性反问 (PaddleX 3.0+ 风格)
                    if hasattr(res, 'rec_texts') and res.rec_texts:
                        # rec_texts 是一个列表
                        ocr_text += "".join([str(t) for t in res.rec_texts])
                    
                    # 尝试字典访问 (旧风格或 JSON 风格)
                    elif isinstance(res, dict):
                        if 'rec_texts' in res:
                            ocr_text += "".join([str(t) for t in res['rec_texts']])
                        elif 'res' in res: # 嵌套结构
                            inner = res.get('res', {})
                            if isinstance(inner, dict):
                                ocr_text += "".join([str(t) for t in inner.get('rec_texts', [])])
                    
                    # 尝试标准列表结构 (旧版 ocr 接口返回风格，以防 predict 返回这种结构)
                    elif isinstance(res, list):
                        for line in res:
                            if isinstance(line, list) and len(line) >= 2:
                                text_elem = line[1]
                                if isinstance(text_elem, (list, tuple)) and len(text_elem) > 0:
                                    ocr_text += str(text_elem[0])
            
            ocr_text = ocr_text.strip()

        except Exception as e_predict:
            print(f"PaddleOCR predict warning/error: {e_predict}")
            # 如果 predict 失败，尝试回退到旧接口 (仅做最后尝试)
            if not ocr_text:
                    try:
                        result = self.engine.ocr(roi_img)
                        if result and isinstance(result, list) and result[0]:
                            for line in result[0]:
                                if isinstance(line, list) and len(line) >= 2:
                                    ocr_text += str(line[1][0])
                    except:
                        pass
        
        return ocr_text
