import os
import sys
import tempfile

# Force WebView2 user profile directory to a user-writeable temp folder
# This prevents E_ACCESSDENIED when python.exe is installed in a restricted directory
os.environ["WEBVIEW2_USER_DATA_FOLDER"] = os.path.join(tempfile.gettempdir(), "MediaTube_WebView2")

# Monkeypatch EdgeChrome to add the missing 'web_view' attribute for compatibility with newer pywebview
from webview.platforms.edgechromium import EdgeChrome
if not hasattr(EdgeChrome, 'web_view'):
    EdgeChrome.web_view = property(lambda self: self.webview)

import threading
import queue
import time
import requests
import io
import webbrowser
from PIL import Image
import customtkinter as ctk
import yt_dlp
from tkwebview2.tkwebview2 import WebView2, have_runtime, install_runtime

# Check and install WebView2 runtime if missing (for Windows compatibility)
try:
    if not have_runtime():
        install_runtime()
except Exception as e:
    print(f"WebView2 runtime check warning: {e}")

# Color Palette Config
THEME_ACCENT = "#8b5cf6"  # Violet/Purple
THEME_ACCENT_HOVER = "#7c3aed"
THEME_BG_DARK = "#0f0f12"
THEME_CARD_BG = "#18181f"
THEME_CARD_BORDER = "#2a2a35"
THEME_TEXT = "#ffffff"
THEME_TEXT_MUTED = "#9ca3af"
THEME_SUCCESS = "#10b981"
THEME_ERROR = "#ef4444"

# Custom HTML template for the ad-free player
HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>MediaTube Player</title>
    <style>
        body {
            margin: 0;
            padding: 0;
            background-color: #000000;
            display: flex;
            justify-content: center;
            align-items: center;
            height: 100vh;
            overflow: hidden;
        }
        video {
            width: 100%;
            height: 100%;
            object-fit: contain;
            outline: none;
        }
    </style>
</head>
<body>
    <video id="player" controls autoplay>
        <source src="{stream_url}" type="video/mp4">
        Your browser does not support the HTML5 video tag.
    </video>
</body>
</html>
"""

class MediaTubeApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        # Configure window
        self.title("MediaTube - Premium YouTube Downloader & Viewer")
        self.geometry("1300x850")
        self.minsize(1100, 750)
        
        # Set theme
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")  # Use system base, customize manually

        # Create downloads folder in the current directory
        self.current_dir = os.path.dirname(os.path.abspath(__file__))
        self.downloads_dir = os.path.join(self.current_dir, "downloads")
        if not os.path.exists(self.downloads_dir):
            os.makedirs(self.downloads_dir)

        # Threading communication queues
        self.metadata_queue = queue.Queue()
        self.progress_queue = queue.Queue()

        # State management variables
        self.current_video_data = None
        self.active_download_thread = None
        self.cancel_download = False
        self.thumbnail_cache = {}  # Cache PIL Images to prevent downloading repeatedly
        
        self.setup_ui()
        self.start_queues_polling()

    def setup_ui(self):
        # Configure Grid layout for Main Window
        # Row 0: Title bar
        # Row 1: Search and URL input bar
        # Row 2: Main workspace split (Left: Controls, Right: Player) - expands
        # Row 3: Related Videos section (Bottom)
        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.configure(fg_color=THEME_BG_DARK)

        # -------------------------------------------------------------
        # 1. Header / Title Bar
        # -------------------------------------------------------------
        header_frame = ctk.CTkFrame(self, fg_color="transparent", height=40)
        header_frame.grid(row=0, column=0, sticky="ew", padx=20, pady=(15, 5))
        
        logo_label = ctk.CTkLabel(
            header_frame, 
            text="MediaTube", 
            font=ctk.CTkFont(family="Segoe UI", size=24, weight="bold"),
            text_color=THEME_ACCENT
        )
        logo_label.pack(side="left")
        
        sub_logo_label = ctk.CTkLabel(
            header_frame, 
            text="  |  Premium Ad-Free Preview & Downloader", 
            font=ctk.CTkFont(family="Segoe UI", size=14),
            text_color=THEME_TEXT_MUTED
        )
        sub_logo_label.pack(side="left", fill="y", pady=(4, 0))

        # Status label
        self.status_label = ctk.CTkLabel(
            header_frame,
            text="Ready",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=THEME_TEXT_MUTED
        )
        self.status_label.pack(side="right", padx=10)

        # -------------------------------------------------------------
        # 2. Search & URL Entry Bar
        # -------------------------------------------------------------
        search_frame = ctk.CTkFrame(self, fg_color=THEME_CARD_BG, height=60, corner_radius=10, border_width=1, border_color=THEME_CARD_BORDER)
        search_frame.grid(row=1, column=0, sticky="ew", padx=20, pady=10)
        search_frame.grid_propagate(False)
        search_frame.grid_columnconfigure(0, weight=1)
        search_frame.grid_rowconfigure(0, weight=1)

        self.url_entry = ctk.CTkEntry(
            search_frame, 
            placeholder_text="Paste YouTube URL here (e.g. https://www.youtube.com/watch?v=...) and press Analyze",
            font=ctk.CTkFont(family="Segoe UI", size=14),
            fg_color="transparent",
            border_width=0,
            text_color=THEME_TEXT
        )
        self.url_entry.grid(row=0, column=0, sticky="ew", padx=(15, 10))
        self.url_entry.bind("<Return>", lambda e: self.trigger_analysis())

        self.analyze_btn = ctk.CTkButton(
            search_frame,
            text="Analyze URL",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            fg_color=THEME_ACCENT,
            hover_color=THEME_ACCENT_HOVER,
            width=130,
            height=36,
            corner_radius=8,
            command=self.trigger_analysis
        )
        self.analyze_btn.grid(row=0, column=1, sticky="e", padx=(10, 10))

        # -------------------------------------------------------------
        # 3. Main Workspace Split (Left Controls, Right Player)
        # -------------------------------------------------------------
        workspace_frame = ctk.CTkFrame(self, fg_color="transparent")
        workspace_frame.grid(row=2, column=0, sticky="nsew", padx=20, pady=10)
        workspace_frame.grid_columnconfigure(0, minsize=480, weight=0)  # Left panel fixed
        workspace_frame.grid_columnconfigure(1, weight=1)  # Right panel expands
        workspace_frame.grid_rowconfigure(0, weight=1)

        # --- LEFT PANEL (Controls & Metadata) ---
        left_panel = ctk.CTkFrame(workspace_frame, fg_color="transparent")
        left_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        left_panel.grid_rowconfigure(0, weight=1)  # Expand metadata card
        left_panel.grid_columnconfigure(0, weight=1)

        # Info Card
        self.info_card = ctk.CTkFrame(
            left_panel, 
            fg_color=THEME_CARD_BG, 
            corner_radius=10, 
            border_width=1, 
            border_color=THEME_CARD_BORDER
        )
        self.info_card.grid(row=0, column=0, sticky="nsew", pady=(0, 10))
        self.info_card.grid_columnconfigure(0, weight=1)
        self.info_card.grid_rowconfigure(3, weight=1) # Description text box expands

        # Placeholder thumbnail
        self.thumbnail_canvas = ctk.CTkLabel(
            self.info_card,
            text="No Video Loaded\nPaste a link above and click Analyze",
            font=ctk.CTkFont(family="Segoe UI", size=14),
            fg_color="#121216",
            height=200,
            corner_radius=8
        )
        self.thumbnail_canvas.grid(row=0, column=0, sticky="ew", padx=15, pady=15)

        # Video Meta Details
        self.title_label = ctk.CTkLabel(
            self.info_card,
            text="Title: N/A",
            font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
            anchor="w",
            justify="left",
            wraplength=440
        )
        self.title_label.grid(row=1, column=0, sticky="ew", padx=15, pady=(0, 5))

        self.meta_sub_label = ctk.CTkLabel(
            self.info_card,
            text="Channel: N/A  •  Duration: 00:00  •  Views: N/A",
            font=ctk.CTkFont(family="Segoe UI", size=13),
            text_color=THEME_TEXT_MUTED,
            anchor="w"
        )
        self.meta_sub_label.grid(row=2, column=0, sticky="ew", padx=15, pady=(0, 5))

        # Description preview box
        self.desc_text = ctk.CTkTextbox(
            self.info_card,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            fg_color="#111116",
            text_color=THEME_TEXT_MUTED,
            border_width=1,
            border_color="#22222a",
            corner_radius=6
        )
        self.desc_text.grid(row=3, column=0, sticky="nsew", padx=15, pady=(0, 15))
        self.desc_text.insert("0.0", "Video description will appear here after analysis.")
        self.desc_text.configure(state="disabled")

        # Downloader Options Card (Save path, Formats, Qualities, Download Trigger)
        options_card = ctk.CTkFrame(
            left_panel, 
            fg_color=THEME_CARD_BG, 
            corner_radius=10, 
            border_width=1, 
            border_color=THEME_CARD_BORDER
        )
        options_card.grid(row=1, column=0, sticky="ew")
        options_card.grid_columnconfigure(1, weight=1)

        # Row 0: Save Directory
        path_label = ctk.CTkLabel(
            options_card, 
            text="Save To:", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        )
        path_label.grid(row=0, column=0, sticky="w", padx=15, pady=(15, 5))

        self.path_entry = ctk.CTkEntry(
            options_card, 
            font=ctk.CTkFont(family="Segoe UI", size=12),
            height=28
        )
        self.path_entry.grid(row=0, column=1, sticky="ew", padx=(0, 5), pady=(15, 5))
        self.path_entry.insert(0, self.downloads_dir)

        path_browse_btn = ctk.CTkButton(
            options_card, 
            text="Browse", 
            width=70, 
            height=28,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self.browse_folder
        )
        path_browse_btn.grid(row=0, column=2, sticky="e", padx=(0, 15), pady=(15, 5))

        # Row 1: Format & Quality Selectors
        format_label = ctk.CTkLabel(
            options_card, 
            text="Format:", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        )
        format_label.grid(row=1, column=0, sticky="w", padx=15, pady=5)

        self.format_menu = ctk.CTkOptionMenu(
            options_card, 
            values=["Video (MP4)", "Audio (MP3)", "Audio (M4A)"],
            font=ctk.CTkFont(family="Segoe UI", size=12),
            height=28,
            command=self.update_quality_options
        )
        self.format_menu.grid(row=1, column=1, sticky="w", padx=(0, 15), pady=5)

        quality_label = ctk.CTkLabel(
            options_card, 
            text="Quality:", 
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        )
        quality_label.grid(row=1, column=1, sticky="e", padx=(0, 10), pady=5)

        self.quality_menu = ctk.CTkOptionMenu(
            options_card, 
            values=["Best Quality", "1080p", "720p", "480p", "360p"],
            font=ctk.CTkFont(family="Segoe UI", size=12),
            height=28
        )
        self.quality_menu.grid(row=1, column=2, sticky="e", padx=(0, 15), pady=5)

        # Row 2: Trimming Frame
        self.trim_frame = ctk.CTkFrame(options_card, fg_color="transparent")
        self.trim_frame.grid(row=2, column=0, columnspan=3, sticky="ew", padx=15, pady=(10, 5))
        self.trim_frame.grid_columnconfigure((1, 4), weight=1)

        # Checkbox
        self.trim_enabled = ctk.BooleanVar(value=False)
        self.trim_checkbox = ctk.CTkCheckBox(
            self.trim_frame,
            text="Trim/Cut Media before download",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            variable=self.trim_enabled,
            command=self.toggle_trim_fields,
            border_color=THEME_CARD_BORDER,
            hover_color=THEME_ACCENT_HOVER,
            fg_color=THEME_ACCENT
        )
        self.trim_checkbox.grid(row=0, column=0, columnspan=6, sticky="w", pady=(0, 10))

        # Start widgets
        self.start_lbl = ctk.CTkLabel(self.trim_frame, text="Start:", font=ctk.CTkFont(family="Segoe UI", size=12))
        self.start_lbl.grid(row=1, column=0, sticky="w", padx=(0, 5))

        self.start_entry = ctk.CTkEntry(self.trim_frame, placeholder_text="00:00", font=ctk.CTkFont(family="Segoe UI", size=12), width=80, height=26)
        self.start_entry.grid(row=1, column=1, sticky="ew", padx=(0, 5))
        self.start_entry.configure(state="disabled")

        self.start_set_btn = ctk.CTkButton(
            self.trim_frame, 
            text="Set Start", 
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            width=75,
            height=26,
            fg_color=THEME_ACCENT,
            hover_color=THEME_ACCENT_HOVER,
            command=lambda: self.set_trim_time(self.start_entry)
        )
        self.start_set_btn.grid(row=1, column=2, sticky="w", padx=(0, 15))
        self.start_set_btn.configure(state="disabled")

        # End widgets
        self.end_lbl = ctk.CTkLabel(self.trim_frame, text="End:", font=ctk.CTkFont(family="Segoe UI", size=12))
        self.end_lbl.grid(row=1, column=3, sticky="w", padx=(0, 5))

        self.end_entry = ctk.CTkEntry(self.trim_frame, placeholder_text="00:00", font=ctk.CTkFont(family="Segoe UI", size=12), width=80, height=26)
        self.end_entry.grid(row=1, column=4, sticky="ew", padx=(0, 5))
        self.end_entry.configure(state="disabled")

        self.end_set_btn = ctk.CTkButton(
            self.trim_frame, 
            text="Set End", 
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            width=75,
            height=26,
            fg_color=THEME_ACCENT,
            hover_color=THEME_ACCENT_HOVER,
            command=lambda: self.set_trim_time(self.end_entry)
        )
        self.end_set_btn.grid(row=1, column=5, sticky="w")
        self.end_set_btn.configure(state="disabled")

        # Row 3: Progress widgets (hidden initially)
        self.progress_bar = ctk.CTkProgressBar(
            options_card, 
            fg_color="#22222a", 
            progress_color=THEME_ACCENT, 
            height=8
        )
        self.progress_bar.grid(row=3, column=0, columnspan=3, sticky="ew", padx=15, pady=(10, 2))
        self.progress_bar.set(0)
        self.progress_bar.grid_remove()

        self.progress_meta_label = ctk.CTkLabel(
            options_card, 
            text="Speed: -- | ETA: -- | 0%", 
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=THEME_TEXT_MUTED
        )
        self.progress_meta_label.grid(row=4, column=0, columnspan=3, sticky="ew", padx=15, pady=(0, 5))
        self.progress_meta_label.grid_remove()

        # Row 5: Action Buttons
        actions_frame = ctk.CTkFrame(options_card, fg_color="transparent")
        actions_frame.grid(row=5, column=0, columnspan=3, sticky="ew", padx=15, pady=(10, 15))
        actions_frame.grid_columnconfigure(0, weight=1)

        self.download_btn = ctk.CTkButton(
            actions_frame,
            text="Download",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            fg_color=THEME_ACCENT,
            hover_color=THEME_ACCENT_HOVER,
            height=40,
            command=self.start_download,
            state="disabled"  # Disabled until a video is analyzed successfully
        )
        self.download_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))

        self.cancel_btn = ctk.CTkButton(
            actions_frame,
            text="Cancel",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            fg_color="#374151",
            hover_color="#4b5563",
            width=100,
            height=40,
            command=self.trigger_cancel,
            state="disabled"
        )
        self.cancel_btn.grid(row=0, column=1, sticky="e", padx=(5, 0))

        # --- RIGHT PANEL (Player Previewer) ---
        self.right_panel = ctk.CTkFrame(
            workspace_frame, 
            fg_color=THEME_CARD_BG, 
            corner_radius=10, 
            border_width=1, 
            border_color=THEME_CARD_BORDER
        )
        self.right_panel.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        self.right_panel.grid_columnconfigure(0, weight=1)
        self.right_panel.grid_rowconfigure(1, weight=1)

        # Player Header controls
        player_header = ctk.CTkFrame(self.right_panel, fg_color="transparent", height=40)
        player_header.grid(row=0, column=0, sticky="ew", padx=15, pady=(10, 5))
        
        player_title = ctk.CTkLabel(
            player_header,
            text="Video Previewer (Ad-Free)",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold")
        )
        player_title.pack(side="left")

        # Player mode toggle
        self.player_mode = ctk.CTkSegmentedButton(
            player_header,
            values=["Ad-Free Player", "YouTube Embed"],
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            selected_color=THEME_ACCENT,
            selected_hover_color=THEME_ACCENT_HOVER,
            command=self.change_player_mode
        )
        self.player_mode.set("Ad-Free Player")
        self.player_mode.pack(side="right")

        # Embedded WebView2 Player Canvas
        self.player_container = ctk.CTkFrame(self.right_panel, fg_color="#000000", corner_radius=6)
        self.player_container.grid(row=1, column=0, sticky="nsew", padx=15, pady=(5, 15))
        self.player_container.grid_rowconfigure(0, weight=1)
        self.player_container.grid_columnconfigure(0, weight=1)

        # Initialize the actual WebView2 control
        self.webview = WebView2(self.player_container, 650, 420)
        self.webview.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        self.webview.load_html("<html><body style='background-color:#000; color:#fff; font-family:sans-serif; display:flex; justify-content:center; align-items:center; height:100vh; margin:0;'><h3>Select a video and press Analyze to preview</h3></body></html>")

        # Handle windows resize to resize WebView2
        self.player_container.bind("<Configure>", self.on_player_resized)

        # -------------------------------------------------------------
        # 4. Footer Section (Related Videos)
        # -------------------------------------------------------------
        footer_card = ctk.CTkFrame(
            self, 
            fg_color=THEME_CARD_BG, 
            height=210, 
            corner_radius=10, 
            border_width=1, 
            border_color=THEME_CARD_BORDER
        )
        footer_card.grid(row=3, column=0, sticky="ew", padx=20, pady=(5, 20))
        footer_card.grid_propagate(False)
        footer_card.grid_columnconfigure(0, weight=1)
        footer_card.grid_rowconfigure(1, weight=1)

        self.footer_title = ctk.CTkLabel(
            footer_card,
            text="Related & Recommended Videos",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold")
        )
        self.footer_title.grid(row=0, column=0, sticky="w", padx=15, pady=(8, 2))

        # Horizontal Scrollable Frame
        self.related_scroll = ctk.CTkScrollableFrame(
            footer_card,
            orientation="horizontal",
            fg_color="transparent",
            height=150
        )
        self.related_scroll.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.related_scroll.grid_rowconfigure(0, weight=1)

        # Initial placeholder cards inside the related row
        self.clear_related_videos("Search a video to load recommendations.")

    # -------------------------------------------------------------
    # UI Interaction & Resizing Handlers
    # -------------------------------------------------------------
    def on_player_resized(self, event):
        # Resize WebView2 dynamically inside canvas
        pass

    def browse_folder(self):
        selected = ctk.filedialog.askdirectory(initialdir=self.path_entry.get())
        if selected:
            self.path_entry.delete(0, "end")
            self.path_entry.insert(0, selected)

    def toggle_trim_fields(self):
        enabled = self.trim_enabled.get()
        state = "normal" if enabled else "disabled"
        self.start_entry.configure(state=state)
        self.start_set_btn.configure(state=state)
        self.end_entry.configure(state=state)
        self.end_set_btn.configure(state=state)

    def set_trim_time(self, target_entry):
        if not self.current_video_data:
            self.update_status("Error: No video loaded to set time!", THEME_ERROR)
            return
            
        if self.player_mode.get() != "Ad-Free Player":
            self.update_status("Error: Set Time requires Ad-Free Player mode", THEME_ERROR)
            return

        # Fetch in a background thread to prevent UI thread deadlock
        threading.Thread(target=self.async_fetch_current_time, args=(target_entry,), daemon=True).start()

    def async_fetch_current_time(self, target_entry):
        try:
            value = self.webview.web_view.evaluate_js("document.getElementById('player').currentTime", True)
            if value is not None:
                seconds = float(value)
                time_str = self.format_duration(seconds)
                self.after(10, lambda: self.update_trim_entry(target_entry, time_str))
        except Exception as e:
            print(f"Error fetching current time: {e}")

    def update_trim_entry(self, entry, value_str):
        orig_state = entry.cget("state")
        entry.configure(state="normal")
        entry.delete(0, "end")
        entry.insert(0, value_str)
        entry.configure(state=orig_state)

    def parse_time_to_seconds(self, time_str):
        time_str = time_str.strip()
        if not time_str:
            return None
        try:
            return float(time_str)
        except ValueError:
            pass
        parts = time_str.split(':')
        try:
            if len(parts) == 2:
                # MM:SS
                m = float(parts[0])
                s = float(parts[1])
                return m * 60 + s
            elif len(parts) == 3:
                # HH:MM:SS
                h = float(parts[0])
                m = float(parts[1])
                s = float(parts[2])
                return h * 3600 + m * 60 + s
            else:
                raise ValueError()
        except Exception:
            raise ValueError(f"Invalid timestamp: '{time_str}'. Use SS, MM:SS, or HH:MM:SS.")

    def update_quality_options(self, format_selection):
        if "Video" in format_selection:
            self.quality_menu.configure(values=["Best Quality", "1080p", "720p", "480p", "360p"])
            self.quality_menu.set("Best Quality")
        elif "Audio" in format_selection:
            self.quality_menu.configure(values=["Best Quality (320kbps)", "High (256kbps)", "Standard (192kbps)", "Low (128kbps)"])
            self.quality_menu.set("Standard (192kbps)")

    def change_player_mode(self, selected_mode):
        if not self.current_video_data:
            return
        self.load_video_preview()

    def clear_related_videos(self, message=""):
        for widget in self.related_scroll.winfo_children():
            widget.destroy()
            
        if message:
            placeholder = ctk.CTkLabel(
                self.related_scroll,
                text=message,
                font=ctk.CTkFont(family="Segoe UI", size=13),
                text_color=THEME_TEXT_MUTED
            )
            placeholder.pack(expand=True, fill="both", pady=40)

    # -------------------------------------------------------------
    # Async Threads - Analysis (Metadata & Recommended)
    # -------------------------------------------------------------
    def is_youtube_url(self, val):
        val = val.strip()
        if "youtube.com" in val or "youtu.be" in val or "youtube-nocookie.com" in val:
            return True
        if len(val) == 11 and all(c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in val):
            return True
        return False

    def trigger_analysis(self):
        input_val = self.url_entry.get().strip()
        if not input_val:
            self.update_status("Error: Input a URL or search query first!", THEME_ERROR)
            return

        if self.is_youtube_url(input_val):
            # Direct video analysis flow
            self.update_status("Analyzing URL...", THEME_ACCENT)
            self.analyze_btn.configure(state="disabled")
            self.download_btn.configure(state="disabled")
            self.clear_related_videos("Loading recommendations...")
            
            # Clear trim inputs if active (so they don't apply to the new video)
            orig_start_state = self.start_entry.cget("state")
            self.start_entry.configure(state="normal")
            self.start_entry.delete(0, "end")
            self.start_entry.configure(state=orig_start_state)
            
            orig_end_state = self.end_entry.cget("state")
            self.end_entry.configure(state="normal")
            self.end_entry.delete(0, "end")
            self.end_entry.configure(state=orig_end_state)
            
            self.webview.load_html("<html><body style='background-color:#000; color:#8b5cf6; font-family:sans-serif; display:flex; justify-content:center; align-items:center; height:100vh; margin:0;'><h3>Extracting metadata...</h3></body></html>")
            threading.Thread(target=self.async_analyze_video, args=(input_val,), daemon=True).start()
        else:
            # Search query flow
            self.update_status("Searching YouTube...", THEME_ACCENT)
            self.analyze_btn.configure(state="disabled")
            self.clear_related_videos("Searching...")
            
            threading.Thread(target=self.async_search_videos, args=(input_val,), daemon=True).start()

    def async_search_videos(self, query):
        try:
            # Extract flat search results using yt-dlp
            search_opts = {
                'extract_flat': True,
                'skip_download': True,
                'quiet': True,
                'no_warnings': True,
            }
            search_query = f"ytsearch10:{query}"
            with yt_dlp.YoutubeDL(search_opts) as ydl:
                search_res = ydl.extract_info(search_query, download=False)
                
            entries = search_res.get('entries', [])
            search_results = []
            
            for entry in entries:
                if entry:
                    rel_uploader = entry.get('uploader') or entry.get('channel') or 'Unknown'
                    rel_thumb_url = ""
                    if entry.get('thumbnails'):
                        rel_thumb_url = entry['thumbnails'][-1]['url']
                    elif entry.get('thumbnail'):
                        rel_thumb_url = entry['thumbnail']

                    # Download thumbnail in background thread
                    rel_thumb_image = None
                    if rel_thumb_url:
                        if rel_thumb_url in self.thumbnail_cache:
                            rel_thumb_image = self.thumbnail_cache[rel_thumb_url]
                        else:
                            try:
                                res_thumb = requests.get(rel_thumb_url, timeout=3)
                                if res_thumb.status_code == 200:
                                    rel_thumb_image = Image.open(io.BytesIO(res_thumb.content))
                                    self.thumbnail_cache[rel_thumb_url] = rel_thumb_image
                            except Exception:
                                pass

                    search_results.append({
                        'id': entry['id'],
                        'title': entry.get('title', 'Unknown Title'),
                        'uploader': rel_uploader,
                        'duration': entry.get('duration'),
                        'thumbnail_image': rel_thumb_image,
                        'url': f"https://www.youtube.com/watch?v={entry['id']}"
                    })

            self.metadata_queue.put({
                'status': 'search_success',
                'query': query,
                'results': search_results
            })

        except Exception as e:
            self.metadata_queue.put({
                'status': 'error',
                'error_msg': f"Search failed: {e}"
            })

    def async_analyze_video(self, url):
        try:
            # Extract metadata and direct stream link (pre-merged up to 720p)
            ydl_opts = {
                'skip_download': True,
                'format': '22/18/best', # Prefer 720p (22) or 360p (18) for ad-free preview
                'quiet': True,
                'no_warnings': True,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                
            video_id = info.get('id')
            title = info.get('title', 'Unknown Title')
            uploader = info.get('uploader', 'Unknown Channel')
            duration = info.get('duration', 0)
            views = info.get('view_count', 0)
            description = info.get('description', 'No description available.')
            
            # Direct stream URL (googlevideo link)
            stream_url = info.get('url')
            
            # Fetch main thumbnail
            thumbnail_url = info.get('thumbnail')
            main_thumb_image = None
            if thumbnail_url:
                try:
                    res = requests.get(thumbnail_url, timeout=5)
                    if res.status_code == 200:
                        main_thumb_image = Image.open(io.BytesIO(res.content))
                except Exception as e:
                    print(f"Failed to fetch main thumbnail: {e}")

            # Fetch Related Videos
            related_videos = []
            try:
                search_opts = {
                    'extract_flat': True,
                    'skip_download': True,
                    'quiet': True,
                    'no_warnings': True,
                }
                search_query = f"ytsearch6:{title}"
                with yt_dlp.YoutubeDL(search_opts) as ydl_search:
                    search_res = ydl_search.extract_info(search_query, download=False)
                    
                entries = search_res.get('entries', [])
                for entry in entries:
                    if entry and entry.get('id') != video_id:
                        rel_uploader = entry.get('uploader') or entry.get('channel') or 'Unknown'
                        rel_thumb_url = ""
                        if entry.get('thumbnails'):
                            rel_thumb_url = entry['thumbnails'][-1]['url']
                        elif entry.get('thumbnail'):
                            rel_thumb_url = entry['thumbnail']

                        # Async pre-download related thumbnails
                        rel_thumb_image = None
                        if rel_thumb_url:
                            if rel_thumb_url in self.thumbnail_cache:
                                rel_thumb_image = self.thumbnail_cache[rel_thumb_url]
                            else:
                                try:
                                    res_thumb = requests.get(rel_thumb_url, timeout=3)
                                    if res_thumb.status_code == 200:
                                        rel_thumb_image = Image.open(io.BytesIO(res_thumb.content))
                                        self.thumbnail_cache[rel_thumb_url] = rel_thumb_image
                                except Exception:
                                    pass

                        related_videos.append({
                            'id': entry['id'],
                            'title': entry.get('title', 'Unknown Title'),
                            'uploader': rel_uploader,
                            'duration': entry.get('duration'),
                            'thumbnail_image': rel_thumb_image,
                            'url': f"https://www.youtube.com/watch?v={entry['id']}"
                        })
            except Exception as e:
                print(f"Error fetching related videos: {e}")

            self.metadata_queue.put({
                'status': 'success',
                'video_id': video_id,
                'title': title,
                'uploader': uploader,
                'duration': duration,
                'views': views,
                'description': description,
                'stream_url': stream_url,
                'thumbnail_image': main_thumb_image,
                'related_videos': related_videos[:5]
            })

        except Exception as e:
            self.metadata_queue.put({
                'status': 'error',
                'error_msg': str(e)
            })

    # -------------------------------------------------------------
    # Async Threads - Downloader (MP4 / MP3 conversion)
    # -------------------------------------------------------------
    def start_download(self):
        if not self.current_video_data:
            return

        save_path = self.path_entry.get().strip()
        if not save_path:
            self.update_status("Error: Select a download path!", THEME_ERROR)
            return

        if not os.path.exists(save_path):
            try:
                os.makedirs(save_path)
            except Exception as e:
                self.update_status(f"Error creating folder: {e}", THEME_ERROR)
                return

        self.cancel_download = False
        
        # Parse trim settings if active
        trim_range = None
        if self.trim_enabled.get():
            start_str = self.start_entry.get().strip()
            end_str = self.end_entry.get().strip()
            
            if not start_str and not end_str:
                self.update_status("Error: Provide Start or End time to trim!", THEME_ERROR)
                return
                
            try:
                start_sec = self.parse_time_to_seconds(start_str) if start_str else 0.0
                end_sec = self.parse_time_to_seconds(end_str) if end_str else None
                
                if start_sec is not None and start_sec < 0:
                    raise ValueError("Start time cannot be negative.")
                if end_sec is not None and end_sec < 0:
                    raise ValueError("End time cannot be negative.")
                if end_sec is not None and start_sec is not None and end_sec <= start_sec:
                    raise ValueError("End time must be greater than Start time.")
                
                trim_range = (start_sec, end_sec)
            except ValueError as ve:
                self.update_status(f"Error: {ve}", THEME_ERROR)
                return

        self.download_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.analyze_btn.configure(state="disabled")
        self.progress_bar.grid()
        self.progress_bar.set(0)
        self.progress_meta_label.grid()
        self.progress_meta_label.configure(text="Preparing download...", text_color=THEME_TEXT_MUTED)
        self.update_status("Downloading...", THEME_ACCENT)

        format_val = self.format_menu.get()
        quality_val = self.quality_menu.get()
        video_url = f"https://www.youtube.com/watch?v={self.current_video_data['video_id']}"

        self.active_download_thread = threading.Thread(
            target=self.async_download_video, 
            args=(video_url, save_path, format_val, quality_val, trim_range),
            daemon=True
        )
        self.active_download_thread.start()

    def async_download_video(self, url, save_path, format_type, quality_type, trim_range=None):
        try:
            from yt_dlp.utils import download_range_func

            ydl_opts = {
                'outtmpl': os.path.join(save_path, '%(title)s.%(ext)s'),
                'progress_hooks': [self.yt_dlp_progress_hook],
                'quiet': True,
                'no_warnings': True,
            }

            if trim_range:
                start_s, end_s = trim_range
                ydl_opts['download_ranges'] = download_range_func(None, [(start_s, end_s)])
                ydl_opts['force_keyframes_at_cuts'] = True

            if "Video" in format_type:
                ydl_opts['merge_output_format'] = 'mp4'
                if quality_type == "Best Quality":
                    ydl_opts['format'] = 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best'
                elif quality_type == "1080p":
                    ydl_opts['format'] = 'bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best'
                elif quality_type == "720p":
                    ydl_opts['format'] = 'bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best'
                elif quality_type == "480p":
                    ydl_opts['format'] = 'bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/best[height<=480][ext=mp4]/best'
                elif quality_type == "360p":
                    ydl_opts['format'] = 'bestvideo[height<=360][ext=mp4]+bestaudio[ext=m4a]/best[height<=360][ext=mp4]/best'
            else:
                if "MP3" in format_type:
                    ydl_opts['format'] = 'bestaudio/best'
                    kbps = "192"
                    if "320" in quality_type:
                        kbps = "320"
                    elif "256" in quality_type:
                        kbps = "256"
                    elif "128" in quality_type:
                        kbps = "128"
                    
                    ydl_opts['postprocessors'] = [{
                        'key': 'FFmpegExtractAudio',
                        'preferredcodec': 'mp3',
                        'preferredquality': kbps,
                    }]
                else:
                    ydl_opts['format'] = 'bestaudio[ext=m4a]/best'

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])

            self.progress_queue.put({'status': 'finished'})

        except Exception as e:
            if "cancelled" in str(e).lower():
                self.progress_queue.put({'status': 'cancelled'})
            else:
                self.progress_queue.put({
                    'status': 'error',
                    'error_msg': str(e)
                })

    def yt_dlp_progress_hook(self, d):
        if self.cancel_download:
            raise Exception("Download cancelled by user")

        if d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            downloaded = d.get('downloaded_bytes') or 0
            speed = d.get('speed') or 0
            eta = d.get('eta') or 0
            
            percent = 0.0
            if total > 0:
                percent = downloaded / total

            self.progress_queue.put({
                'status': 'downloading',
                'percent': percent,
                'speed': speed,
                'eta': eta
            })

    def trigger_cancel(self):
        self.cancel_download = True
        self.update_status("Cancelling download...", THEME_ACCENT)
        self.cancel_btn.configure(state="disabled")

    # -------------------------------------------------------------
    # Queue Polling Loops (Scheduled via after())
    # -------------------------------------------------------------
    def start_queues_polling(self):
        self.poll_metadata_queue()
        self.poll_progress_queue()

    def poll_metadata_queue(self):
        try:
            while True:
                data = self.metadata_queue.get_nowait()
                self.analyze_btn.configure(state="normal")
                
                if data['status'] == 'success':
                    self.current_video_data = data
                    self.update_status("Analysis Complete", THEME_SUCCESS)
                    self.footer_title.configure(text="Related & Recommended Videos")
                    
                    self.title_label.configure(text=f"Title: {data['title']}")
                    duration_str = self.format_duration(data['duration'])
                    views_str = self.format_views(data['views'])
                    self.meta_sub_label.configure(
                        text=f"Channel: {data['uploader']}  •  Duration: {duration_str}  •  Views: {views_str}"
                    )
                    
                    self.desc_text.configure(state="normal")
                    self.desc_text.delete("0.0", "end")
                    self.desc_text.insert("0.0", data['description'])
                    self.desc_text.configure(state="disabled")

                    if data['thumbnail_image']:
                        img = data['thumbnail_image']
                        w, h = img.size
                        new_h = int((440 / w) * h)
                        img_scaled = img.resize((440, new_h), Image.Resampling.LANCZOS)
                        ctk_img = ctk.CTkImage(light_image=img_scaled, dark_image=img_scaled, size=(440, new_h))
                        self.thumbnail_canvas.configure(image=ctk_img, text="")
                    else:
                        self.thumbnail_canvas.configure(image=None, text="Thumbnail unavailable")

                    self.load_video_preview()

                    self.clear_related_videos()
                    if data['related_videos']:
                        for i, item in enumerate(data['related_videos']):
                            self.create_related_card(item, i)
                    else:
                        self.clear_related_videos("No recommendations found.")

                    self.download_btn.configure(state="normal")

                elif data['status'] == 'search_success':
                    self.update_status("Search Complete", THEME_SUCCESS)
                    self.footer_title.configure(text=f"Search Results for: \"{data['query']}\"")
                    
                    self.clear_related_videos()
                    if data['results']:
                        for i, item in enumerate(data['results']):
                            self.create_related_card(item, i)
                    else:
                        self.clear_related_videos("No videos found matching your query.")

                elif data['status'] == 'error':
                    self.update_status("Analysis/Search Failed", THEME_ERROR)
                    self.thumbnail_canvas.configure(image=None, text="Thumbnail unavailable")
                    self.title_label.configure(text="Title: Error loading details")
                    self.meta_sub_label.configure(text="Channel: N/A  •  Duration: 00:00  •  Views: N/A")
                    
                    self.desc_text.configure(state="normal")
                    self.desc_text.delete("0.0", "end")
                    self.desc_text.insert("0.0", f"Error details:\n{data['error_msg']}")
                    self.desc_text.configure(state="disabled")
                    
                    self.webview.load_html("<html><body style='background-color:#000; color:#ef4444; font-family:sans-serif; display:flex; justify-content:center; align-items:center; height:100vh; margin:0;'><h3>Error extracting details. Please try another query or URL.</h3></body></html>")
                    self.clear_related_videos("Operation failed.")
                    self.download_btn.configure(state="disabled")

                self.metadata_queue.task_done()
        except queue.Empty:
            pass
        
        self.after(100, self.poll_metadata_queue)

    def poll_progress_queue(self):
        try:
            while True:
                data = self.progress_queue.get_nowait()
                
                if data['status'] == 'downloading':
                    percent = data['percent']
                    self.progress_bar.set(percent)
                    
                    speed = data.get('speed') or 0
                    if speed > 1024 * 1024:
                        speed_str = f"{speed / (1024 * 1024):.1f} MB/s"
                    elif speed > 1024:
                        speed_str = f"{speed / 1024:.0f} KB/s"
                    else:
                        speed_str = f"{speed:.0f} B/s"

                    eta = data.get('eta') or 0
                    if eta:
                        eta_str = f"{eta // 60:02d}:{eta % 60:02d}"
                    else:
                        eta_str = "--:--"

                    self.progress_meta_label.configure(
                        text=f"Speed: {speed_str} | ETA: {eta_str} | {percent*100:.1f}%",
                        text_color=THEME_TEXT
                    )

                elif data['status'] == 'finished':
                    self.progress_bar.set(1.0)
                    self.progress_meta_label.configure(
                        text="Download Complete! File saved successfully.",
                        text_color=THEME_SUCCESS
                    )
                    self.update_status("Completed!", THEME_SUCCESS)
                    self.reset_download_widgets()

                elif data['status'] == 'cancelled':
                    self.progress_bar.set(0)
                    self.progress_meta_label.configure(
                        text="Download cancelled by user.",
                        text_color=THEME_ERROR
                    )
                    self.update_status("Cancelled", THEME_ERROR)
                    self.reset_download_widgets()
                    self.cleanup_temp_files()

                elif data['status'] == 'error':
                    self.progress_bar.set(0)
                    self.progress_meta_label.configure(
                        text=f"Error: {data['error_msg']}",
                        text_color=THEME_ERROR
                    )
                    self.update_status("Error", THEME_ERROR)
                    self.reset_download_widgets()
                    self.cleanup_temp_files()

                self.progress_queue.task_done()
        except queue.Empty:
            pass
            
        self.after(100, self.poll_progress_queue)

    # -------------------------------------------------------------
    # Helper Functions
    # -------------------------------------------------------------
    def load_video_preview(self):
        if not self.current_video_data:
            return

        mode = self.player_mode.get()
        video_id = self.current_video_data['video_id']
        stream_url = self.current_video_data['stream_url']

        if mode == "Ad-Free Player" and stream_url:
            html_content = HTML_TEMPLATE.replace("{stream_url}", stream_url)
            self.webview.load_html(html_content)
        else:
            embed_url = f"https://www.youtube.com/embed/{video_id}?autoplay=1&rel=0&modestbranding=1"
            self.webview.load_url(embed_url)

    def create_related_card(self, item, col_idx):
        card = ctk.CTkFrame(
            self.related_scroll, 
            width=230, 
            height=140, 
            fg_color="#1f1f27", 
            corner_radius=6, 
            border_width=1, 
            border_color="#2c2c36"
        )
        card.grid(row=0, column=col_idx, padx=8, pady=5)
        card.grid_propagate(False)
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(2, weight=1)

        def on_click(event=None):
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, item['url'])
            self.trigger_analysis()

        thumb_label = ctk.CTkLabel(card, text="No Image", height=70, fg_color="#121216", corner_radius=4)
        thumb_label.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 2))
        
        if item['thumbnail_image']:
            img = item['thumbnail_image']
            w, h = img.size
            new_h = int((218 / w) * h)
            if new_h > 70:
                new_h = 70
            img_scaled = img.resize((218, new_h), Image.Resampling.LANCZOS)
            ctk_img = ctk.CTkImage(light_image=img_scaled, dark_image=img_scaled, size=(218, new_h))
            thumb_label.configure(image=ctk_img, text="")
            
        thumb_label.bind("<Button-1>", on_click)

        title_text = item['title']
        if len(title_text) > 42:
            title_text = title_text[:39] + "..."
            
        title_lbl = ctk.CTkLabel(
            card,
            text=title_text,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=THEME_TEXT,
            anchor="nw",
            justify="left",
            wraplength=218
        )
        title_lbl.grid(row=1, column=0, sticky="nsew", padx=8, pady=(2, 0))
        title_lbl.bind("<Button-1>", on_click)

        duration_str = self.format_duration(item['duration'])
        uploader_text = item['uploader']
        if len(uploader_text) > 16:
            uploader_text = uploader_text[:14] + ".."
            
        sub_info_lbl = ctk.CTkLabel(
            card,
            text=f"{uploader_text}  •  {duration_str}",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=THEME_TEXT_MUTED,
            anchor="sw",
            justify="left"
        )
        sub_info_lbl.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 6))
        sub_info_lbl.bind("<Button-1>", on_click)

        for w in (card, thumb_label, title_lbl, sub_info_lbl):
            w.configure(cursor="hand2")

    def reset_download_widgets(self):
        self.download_btn.configure(state="normal")
        self.cancel_btn.configure(state="disabled")
        self.analyze_btn.configure(state="normal")

    def cleanup_temp_files(self):
        try:
            path = self.path_entry.get().strip()
            if os.path.exists(path):
                for f in os.listdir(path):
                    if f.endswith(".part") or f.endswith(".ytdl"):
                        try:
                            os.remove(os.path.join(path, f))
                        except Exception:
                            pass
        except Exception as e:
            print(f"Cleanup error: {e}")

    def update_status(self, text, color=None):
        self.status_label.configure(text=text)
        if color:
            self.status_label.configure(text_color=color)
        else:
            self.status_label.configure(text_color=THEME_TEXT_MUTED)

    def format_duration(self, seconds):
        if not seconds:
            return "00:00"
        seconds = int(seconds)
        h = seconds // 3600
        m = (seconds % 3600) // 60
        s = seconds % 60
        if h > 0:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    def format_views(self, views):
        if not views:
            return "N/A"
        views = int(views)
        if views >= 1_000_000_000:
            return f"{views / 1_000_000_000:.1f}B"
        elif views >= 1_000_000:
            return f"{views / 1_000_000:.1f}M"
        elif views >= 1_000:
            return f"{views / 1_000:.1f}K"
        return str(views)

if __name__ == "__main__":
    from System.Threading import Thread, ApartmentState, ThreadStart
    
    def run():
        app = MediaTubeApp()
        app.mainloop()
        
    t = Thread(ThreadStart(run))
    t.ApartmentState = ApartmentState.STA
    t.Start()
    t.Join()
