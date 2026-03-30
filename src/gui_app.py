import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk
import cv2
import threading
import time
import serial.tools.list_ports 

# 导入自定义模块
from src.ocr_engine import OCREngineWrapper
from src.image_process import process_frame
from src.streamers import stream_wifi_frames, send_wifi_command, SerialCamera

class CameraHostApp:
    def __init__(self, root):
        self.root = root
        self.root.title("ESP32-S3 Camera Host (Refactored)")
        self.root.geometry("1000x700")

        # --- 状态变量 ---
        self.is_running = False
        self.connection_mode = tk.StringVar(value="WiFi") # "WiFi" or "Serial"
        self.serial_port_var = tk.StringVar()
        self.wifi_ip_var = tk.StringVar(value="192.168.x.x") # 替换为实际 IP
        self.last_code_data = ""
        
        # --- 初始化模块 ---
        self.ocr_wrapper = OCREngineWrapper()
        self.serial_camera = SerialCamera()

        # --- GUI 布局 ---
        self.create_controls()
        self.create_display()

    def create_controls(self):
        control_frame = ttk.LabelFrame(self.root, text="设置与控制", padding=10)
        control_frame.pack(side=tk.LEFT, fill=tk.Y, padx=5, pady=5)

        # 连接模式选择
        ttk.Label(control_frame, text="连接方式:").pack(anchor=tk.W, pady=2)
        ttk.Radiobutton(control_frame, text="WiFi (HTTP)", variable=self.connection_mode, value="WiFi", command=self.update_ui_state).pack(anchor=tk.W)
        ttk.Radiobutton(control_frame, text="Serial (USB)", variable=self.connection_mode, value="Serial", command=self.update_ui_state).pack(anchor=tk.W)

        # WiFi 设置
        self.wifi_frame = ttk.Frame(control_frame)
        self.wifi_frame.pack(fill=tk.X, pady=10)
        ttk.Label(self.wifi_frame, text="ESP32 IP 地址:").pack(anchor=tk.W)
        ttk.Entry(self.wifi_frame, textvariable=self.wifi_ip_var).pack(fill=tk.X)

        # Serial 设置
        self.serial_frame = ttk.Frame(control_frame)
        # self.serial_frame.pack(fill=tk.X, pady=10) # 默认隐藏，根据选择显示
        ttk.Label(self.serial_frame, text="串口号:").pack(anchor=tk.W)
        self.port_combo = ttk.Combobox(self.serial_frame, textvariable=self.serial_port_var)
        self.port_combo.pack(fill=tk.X)
        self.refresh_ports()
        ttk.Button(self.serial_frame, text="刷新串口", command=self.refresh_ports).pack(fill=tk.X, pady=2)

        # 启动/停止按钮
        ttk.Separator(control_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        self.btn_start = ttk.Button(control_frame, text="开始接收画面", command=self.toggle_stream)
        self.btn_start.pack(fill=tk.X, pady=5)

        # 灯光控制
        ttk.Separator(control_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        ttk.Label(control_frame, text="补光灯控制:").pack(anchor=tk.W)
        ttk.Button(control_frame, text="开灯 (ON)", command=lambda: self.control_lamp(True)).pack(fill=tk.X, pady=2)
        ttk.Button(control_frame, text="关灯 (OFF)", command=lambda: self.control_lamp(False)).pack(fill=tk.X, pady=2)

        # 识别结果显示
        ttk.Separator(control_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        ttk.Label(control_frame, text="最新识别结果:").pack(anchor=tk.W)
        self.lbl_result = tk.Text(control_frame, height=5, width=25)
        self.lbl_result.pack(fill=tk.X, pady=2)

        self.update_ui_state() # 初始化 UI 状态

    def create_display(self):
        display_frame = ttk.LabelFrame(self.root, text="实时监控", padding=10)
        display_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        self.lbl_video = ttk.Label(display_frame, text="等待连接...", anchor=tk.CENTER)
        self.lbl_video.pack(fill=tk.BOTH, expand=True)

    def update_ui_state(self):
        mode = self.connection_mode.get()
        if mode == "WiFi":
            self.wifi_frame.pack(fill=tk.X, pady=10)
            self.serial_frame.pack_forget()
        else:
            self.wifi_frame.pack_forget()
            self.serial_frame.pack(fill=tk.X, pady=10)

    def refresh_ports(self):
        ports = [port.device for port in serial.tools.list_ports.comports()]
        self.port_combo['values'] = ports
        if ports:
            self.port_combo.current(0)

    def toggle_stream(self):
        if not self.is_running:
            self.is_running = True
            self.btn_start.config(text="停止接收")
            # 启动线程
            self.thread = threading.Thread(target=self.video_loop, daemon=True)
            self.thread.start()
        else:
            self.is_running = False
            self.btn_start.config(text="开始接收画面")
            # 注意：SerialCamera 关闭逻辑在 video_loop 结束时处理
            # 也可以在这里强制设置标志位

    def control_lamp(self, state):
        mode = self.connection_mode.get()
        cmd = "on" if state else "off"
        
        try:
            if mode == "WiFi":
                ip = self.wifi_ip_var.get()
                threading.Thread(target=send_wifi_command, args=(ip, cmd), daemon=True).start()
            else:
                if self.serial_camera.is_open():
                    cmd_str = "L1\n" if state else "L0\n"
                    self.serial_camera.send_command(cmd_str)
                else:
                    messagebox.showwarning("提示", "串口未连接，请先点击'开始接收画面'")
        except Exception as e:
            print(f"Control Error: {e}")

    def video_loop(self):
        mode = self.connection_mode.get()
        print(f"Starting video loop in {mode} mode")
        
        try:
            if mode == "WiFi":
                self.run_wifi_stream()
            else:
                self.run_serial_stream()
        except Exception as e:
             print(f"Video Loop Error: {e}")
        finally:
             self.is_running = False
             self.root.after(0, lambda: self.btn_start.config(text="开始接收画面"))

    def run_wifi_stream(self):
        ip = self.wifi_ip_var.get()
        # 将 is_running 包装成 lambda，方便 generator 检查终止条件
        frame_generator = stream_wifi_frames(ip, lambda: self.is_running)
        
        for frame in frame_generator:
            if not self.is_running: 
                break
            self.handle_frame(frame)
        
        print("WiFi stream ended.")

    def run_serial_stream(self):
        port = self.serial_port_var.get()
        if self.serial_camera.open(port):
            try:
                while self.is_running:
                    frame = self.serial_camera.get_frame()
                    if frame is not None:
                        self.handle_frame(frame)
                    # 避免 CPU 占用过高，略微休眠? 
                    # 串口读取已有 timeout，且 get_frame 若无数据会稍微阻塞一下
                    # time.sleep(0.01) 
            finally:
                self.serial_camera.close()
                print("Serial stream ended.")
        else:
            self.root.after(0, lambda: messagebox.showerror("错误", f"无法打开串口 {port}"))

    def handle_frame(self, frame):
        # 核心图像处理
        processed_frame, detections = process_frame(frame, self.ocr_wrapper)
        
        # 更新 GUI 识别结果
        if detections:
            # 假设只处理最后一个检测到的 (或者列表遍历)
            # 这里简单起见，取最后一个
            last_item = detections[-1]
            code_data = last_item['data']
            code_type = last_item['type']
            
            if code_data != self.last_code_data:
                self.last_code_data = code_data
                timestamp = time.strftime("%H:%M:%S")
                log_msg = f"[{timestamp}] {code_type}: {code_data}\n"
                
                self.root.after(0, lambda m=log_msg: self.lbl_result.insert(tk.END, m))
                self.root.after(0, lambda: self.lbl_result.see(tk.END))

        # 显示图像
        self.show_image(processed_frame)

    def show_image(self, frame):
        try:
            # OpenCV 是 BGR，Tkinter (PIL) 需要 RGB
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img_pil = Image.fromarray(frame_rgb)
            
            # 使用固定大小，保持比例
            display_w = 640
            display_h = 480
            img_pil = img_pil.resize((display_w, display_h), Image.Resampling.LANCZOS)
            
            imgtk = ImageTk.PhotoImage(image=img_pil)
            
            # 更新 Label (必须在主线程执行)
            # 注意：在很多 Tkinter 实现中，直接设置 config 可能有闪烁或线程安全问题
            # 但 after 是线程安全的
            def update_label():
                self.lbl_video.config(image=imgtk)
                self.lbl_video.image = imgtk # 防止垃圾回收
            
            self.root.after(0, update_label)
            
        except Exception as e:
            print(f"Display Error: {e}")
