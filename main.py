import tkinter as tk
from src.gui_app import CameraHostApp

if __name__ == "__main__":
    try:
        root = tk.Tk()
        app = CameraHostApp(root)
        root.mainloop()
    except Exception as e:
        print(f"Application crashed: {e}")
        import traceback
        traceback.print_exc()
