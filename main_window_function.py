from calendar import month
from turtledemo.penrose import start
import random
import fileIO
import newport_1835c_serial
import plotting_module
import serial_manage
from PyQt6.QtCore import pyqtSlot, QTimer, Qt, pyqtSignal, QCoreApplication
from PyQt6.QtWidgets import QApplication, QMainWindow, QVBoxLayout, QWidget, QMessageBox, QFileDialog
import pyqtgraph as pg
from PyQt6.QtGui import QPalette, QColor
import time
import datetime
import triax_320
from mono_ui import Ui_MainWindow  # Import the generated UI class
import GSC_02_functions as gsc_functions
import pyvisa
import threading
import json
import os
import numpy as np

def get_dark_palette():
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(127, 127, 127))
    palette.setColor(QPalette.ColorRole.WindowText, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.Base, QColor(127, 127, 127))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(127, 53, 53))
    palette.setColor(QPalette.ColorRole.ToolTipBase, Qt.GlobalColor.gray)
    palette.setColor(QPalette.ColorRole.ToolTipText, Qt.GlobalColor.green)
    palette.setColor(QPalette.ColorRole.Text, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.Button, QColor(127, 127, 127))
    palette.setColor(QPalette.ColorRole.ButtonText, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.Link, QColor(42, 130, 218))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
    palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.black)
    return palette

def get_light_palette():
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.WindowText, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.Base, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(245, 245, 245))
    palette.setColor(QPalette.ColorRole.ToolTipBase, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.ToolTipText, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.Text, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.Button, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.ButtonText, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.Link, QColor(0, 120, 215))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(0, 120, 215))
    palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.white)
    palette.setColor(QPalette.ColorRole.Accent, Qt.GlobalColor.blue)
    return palette


class MainWindow(QMainWindow):
    update_powermeter_plot_signal = pyqtSignal()
    update_monoscan_remainstep_signal = pyqtSignal(int)
    update_monoscan_remaintest_signal = pyqtSignal(int)
    def __init__(self):
        """Initializes the MainWindow object with the spectrometer device information.
        """
        super().__init__()
        self.ui = Ui_MainWindow()  # Create an instance of the UI class
        self.ui.setupUi(self)  # Set up the UI

        # Device state:
        self.stage_started = False
        # self.spectrometer_connected = False
        self.stage_connected = False
        self.plotting_started = False
        # Track the current mode:
        self.is_dark_mode = True
        self.toggle_palette()  # Set the initial palette
        # To keep track of the row count for caching:
        self.row_count = 0
        # for mono scan function and plot update:
        self.x_values = []
        self.mono_wavelengths = []
        self.y_values = []
        self.mapping_exists: bool = False
        self.mapping_coefficients: tuple[float | None, float | None] = (None, None)
        self.min_resolution: float | None = None
        self.test_num = 0

        # flag for mono scan loop:
        self.mono_stop_flag = threading.Event()
        self.mono_stop_flag.set()

        # Initialize objects for mono initilization dialog:
        self.msg_box = None
        self.mono_init_countdown = 100
        self.mono_init_timer = QTimer(self)
        self.mono_init_timer.timeout.connect(self.update_mono_init_dialog_countdown)

        # Initialize the plot data object:
        self.plot_data = None
        # Initialize the worker thread object:
        self.thread = None

        self.stage = gsc_functions.GSC02Controller()

        # Create a PyQtGraph plot widget and add it to the plotwidget:
        self.plot_widget = pg.PlotWidget()
        layout = QVBoxLayout()
        layout.addWidget(self.plot_widget)
        self.ui.plotwidget.setLayout(layout)

        # Initialize the start position check timer:
        self.position_check_timer = QTimer(self)
        self.position_check_timer.timeout.connect(self.check_device_position)
        self.check_time = 2000
        self.check_position_retries = 0
        self.max_retries = 15  # Timeout after 15 retries (30 secs)


        # create power meter object:
        self.power_meter = newport_1835c_serial.Newport1835C()
        # create mono object:
        rm = pyvisa.ResourceManager()
        self.mono = triax_320.Triax320(resource_manager=rm)
        # file handling:
        self.file = fileIO.FileIO()
        self.plot = plotting_module.PlotData(self.plot_widget)
        self.ui_functions_init()
        self.ui_set_labels()
        self.signals_connect()
        self.init_ui_connections()
        self.initialize_ui_mode()

        # Start the power meter readings timer with a 500 ms interval
        self.start_power_meter_timer(timer_interval=500)
        # motor check status timer for mono goto button:
        self.setup_motor_status_timer()

    def signals_connect(self):
        """Connect qt signals with the functions to perform"""
        # plot update signal

        #self.update_powermeter_plot_signal.connect(lambda: self.plot.update_plot(self.x_values, self.y_values,
                                                                                 #unit=self.power_meter.device_unit))
        self.update_powermeter_plot_signal.connect(
            lambda: self.plot.update_plot(
                self.mono_wavelengths if self.mono_wavelengths else self.x_values,
                self.y_values,
                unit=self.power_meter.device_unit,
                mono_unit='nm' if self.mono_wavelengths else 'step'
            )
        )

        self.ui.mono_wl_spinbox.valueChanged.connect(self.update_step_display)

        # mono signals:
        self.mono.signals.log_message_signal.connect(self.mono_and_power_meter_log)
        self.mono.signals.slit_signal.connect(self.mono_slit_label_set_text)
        self.mono.signals.init_mono_signal.connect(self.prompt_initmono_at_start)
        self.mono.signals.mono_start_init_signal.connect(self.show_initialization_dialog)
        self.mono.signals.mono_initialized_signal.connect(self.close_mono_init_dialog)
        self.mono.signals.mono_init_failed_signal.connect(self.close_mono_init_dialog)

        # power meter signals:
        self.power_meter.signals.log_message_signal.connect(self.mono_and_power_meter_log)
        # mono_scan_signals:
        self.update_monoscan_remainstep_signal.connect(self.mono_remaining_step)
        self.update_monoscan_remaintest_signal.connect(self.mono_remaining_test)
        # Initialize the signals object for worker threads to control main window:
        self.signals = gsc_functions.StepSignal()
        self.signals.remaining_step_signal.connect(self.update_remaining_steps)
        self.signals.plot_update_signal.connect(self.update_plot)
        self.signals.auto_save_signal.connect(self.auto_save)

    def ui_functions_init(self):
        """initialized ui's functions"""
        self.connect_button_signal()
        self.connect_Qaction_signals()
        self.update_port_list()

    def update_remaining_steps(self, remaining_steps):
        """Update the remaining steps label in the UI."""
        self.ui.remaining_steps_label.setText(f"remaining steps: {remaining_steps}")

    def connect_button_signal(self):
        """Connect UI buttons to their respective methods.
        """
        self.ui.update_port_button.clicked.connect(self.update_port_list)
        self.ui.get_position_button.clicked.connect(self.get_stage_position)
        self.ui.goto_position_button.clicked.connect(self.goto_position)
        self.ui.confir_input_button.clicked.connect(self.confirm_stage_parameters_input)
        self.ui.start_stage_button.clicked.connect(self.start_stepping)
        self.ui.stop_stage_button.clicked.connect(self.stop_stepping)
        self.ui.test_button.clicked.connect(self.test_function)
        self.ui.start_mono_button.clicked.connect(self.start_mono_scan)
        self.ui.stop_mono_button.clicked.connect(self.stop_mono_scan)
        self.ui.mono_confirm_slit_size_button.clicked.connect(self.adjust_mono_slit)
        self.ui.test_button2.clicked.connect(self.test_function_2)
        self.ui.emergenency_stop_botton.clicked.connect(self.ultimate_stop)
        self.ui.mono_goto_button.clicked.connect(self.mono_goto_button_clicked)
    
    def init_ui_connections(self):
    # This connects the UI button object to the logic function below
        self.ui.exit_toggle_btn.clicked.connect(self.handle_mirror_switch)

    def handle_mirror_switch(self):
        if not self.mono.device_connected:
            self.mono_and_power_meter_log("Error: Monochromator not connected.")
            return

    # Check if a scan is running before moving physical parts
        if not self.mono_stop_flag.is_set():
            self.mono_and_power_meter_log("Cannot switch ports during active scan!")
            return

    # Logic based on your updated set_exit_mirror:
    # 0 = Front Exit (f0), 1 = Side Exit (e0)
    # Default to Front Exit (0) if current_mirror_pos is not yet set
        current_pos = getattr(self.mono, 'current_mirror_pos', 0)
        new_pos = 1 if current_pos == 0 else 0 

    # Execute the hardware command through your modified set_exit_mirror method
        self.mono.set_exit_mirror(new_pos)
        self.mono.current_mirror_pos = new_pos

    # Update UI labels to reflect the new state
        port_label = "Side Exit" if new_pos == 1 else "Front Exit"
        self.ui.current_exit_label.setText(f"Active Port: {port_label}")
    
    # Log the action for the user
        self.mono_and_power_meter_log(f"Mirror moved to {port_label}.")
        
    def connect_Qaction_signals(self):
        """Connect the QAction signals to their respective methods.
        """
        self.ui.actionDark_Light_mode.triggered.connect(self.toggle_palette)
        self.ui.actionConnect_stage.triggered.connect(self.connect_stage)
        self.ui.actionClose_stage.triggered.connect(self.close_connection)
        self.ui.actionConnect_spectrometer.triggered.connect(self.connect_spectrometer)
        self.ui.actionClose_spectrometer.triggered.connect(self.close_spectrometer)
        self.ui.actionChange_data_directory.triggered.connect(self.change_save_location)
        self.ui.actionExport.triggered.connect(self.export_csv)
        self.ui.actionReturn_to_home.triggered.connect(self.stage.go_to_mechanical_origin_command)
        self.ui.actionStart_ploting.triggered.connect(self.start_continuous_update)
        self.ui.actionStop_plotting.triggered.connect(self.stop_continuous_update)
        self.ui.actionConnec_power_meter.triggered.connect(lambda: self.power_meter.connect_device(
            port=self.ui.com_port_comboBox.currentText()))
        self.ui.actionClose_power_meter.triggered.connect(self.power_meter.disconnect_device)
        self.ui.actionConnect_monochromator.triggered.connect(self.mono.connect_device)
        self.ui.actionclose_monochromator.triggered.connect(self.mono.close_device)
        self.ui.actionInitialize_monochromator.triggered.connect(self.initialize_motor_with_prompt)
        self.ui.actionCheck_monochromator_state.triggered.connect(self.check_mono_program_state_ui)
        self.ui.actionEnter_main_program.triggered.connect(self.mono_enter_main_program_ui)
        self.ui.actionGet_current_position.triggered.connect(self.set_mono_pos_label)
        self.ui.actionCheck_limit.triggered.connect(self.ui_check_motor_limit)
        self.ui.actionCheck_motor_status.triggered.connect(self.ui_check_motor_status)

    def setup_motor_status_timer(self, timer_interval=1000, max_wait=10000):
        """Set up the timer in __init__ to check the motor status.
        :param timer_interval: number of milliseconds to wait between checks
        :param max_wait: maximum time to wait for the motor to become idle"""
        self.motor_status_timer = QTimer(self)
        self.motor_status_timer.setInterval(timer_interval)  # 1000 ms
        # connect the timeout signal to the check_motor_idle method
        self.motor_status_timer.timeout.connect(self.check_motor_idle)
        self.motor_wait_elapsed = 0
        self.motor_max_wait = max_wait  # 10 seconds

    def check_motor_idle(self):
        """Check the motor status and update the UI accordingly."""
        status = self.mono.get_motor_status()
        # for testing purpose----------------:
        # status = random.choice(["idle", "busy", "error", "disconnected", "unknown"])
        # status = "busy"
        # --------------------------------
        print(f"Motor status: {status}")
        # if the motor is idle, stop the timer and update the UI
        if status == 'idle':
            self.motor_status_timer.stop()
            self.set_mono_pos_label()
            self.mono_and_power_meter_log("Motor reached target position.")
        # if the motor is not as expected, log the error and stop the timer
        elif status in ('error', 'disconnected', 'unknown'):
            self.motor_status_timer.stop()
            self.mono_and_power_meter_log("Motor error/disconnected.")
        # if the motor is stillmoving, increment the elapsed time
        elif status == 'busy':
            self.motor_wait_elapsed += self.motor_status_timer.interval()
            self.mono_and_power_meter_log(f"Motor is busy, waiting for {self.motor_wait_elapsed} ms.")
            if self.motor_wait_elapsed >= self.motor_max_wait:
                self.motor_status_timer.stop()
                self.mono_and_power_meter_log("Timeout waiting for motor idle.")

    def start_motor_status_timer(self):
        """Start the motor status timer to check the motor status periodically."""
        self.motor_wait_elapsed = 0
        self.motor_status_timer.start()

    def start_power_meter_timer(self, timer_interval=1000):
        """Start the timer to read power meter data periodically.
        :param timer_interval: number of milliseconds to wait between readings"""
        self.power_timer = QTimer(self)
        self.power_timer.timeout.connect(self.ui_read_power_meter)
        self.power_timer.start(timer_interval)  # every 1000 ms = 1 second

    def ui_set_labels(self):
        """Initialized the labels in the UI"""
        self.ui.file_location_label.setText(f"{self.file.saved_location}")
        self.ui.current_filename_label.setText(f"{self.file.file_name}")

    def mono_and_power_meter_log(self, message):
        """Log messages to the mono and power meter log browser"""
        self.ui.mono_powermeter_log.append(f"{time.asctime()}: "+ message)

    def connect_spectrometer(self):
        """(No use)"""
        # # print("Connecting spectrometer")
        # # try:
        # self.plot_data = PlotData(self.vid, self.pid, self.dll_path, self.plot_widget)
        # if self.plot_data.spectrometer.get_device_amount() == 0:
        #     self.ui.spec_status.append("Connection Error", "No spectrometer devices found.")
        #     return
        # # # except Exception as e:
        # # QMessageBox.critical(self, "Connection Error", f"Failed to connect spectrometer: {e}")
        # self.ui.spec_status.append("Spectrometer connected successfully.")
        # print(f"{self.plot_data.spectrometer.device_handle} connected successfully.")
        # self.spectrometer_connected = True
        # self.wavelengths = self.plot_data.spectrometer.get_wavelength()
        # self.current_intensity_data = self.plot_data.get_spectrometer_data(self.integration_time)
        # self.plot_data.init_cache()
        # self.ui.file_location_label.setText(f"Save location: \n {self.plot_data.default_save_dir}")
        pass

    @pyqtSlot()
    def set_reference_plot(self):
        """(No use)"""
        pass

    @pyqtSlot()
    def update_plot(self):
        """(No use)"""
        pass
        # if not self.spectrometer_connected:
        #     self.stop_continuous_update()
        #     self.ui.spec_status.append("Please connect the spectrometer first.")
        #     return
        # else:
        #     result = self.plot_data.update_plot(self.integration_time, self.spectrometer_connected)
        #     if result == -1:
        #         if self.stage_started:
        #             self.stop_stepping()
        #         if self.plotting_started:
        #             self.stop_continuous_update()

    def update_port_list(self):
        """Update the list of available COM ports in the UI
        """
        port_list = serial_manage.update_port_list()
        self.ui.com_port_comboBox.clear()
        for port in port_list:
            self.ui.com_port_comboBox.addItem(port)

    def connect_stage(self):
        """Establish the connection of the stage to the selected COM port
        """
        self.stage.connect(self.ui.com_port_comboBox.currentText())
        if self.stage.gsc02_device.is_open:
            self.ui.stage_status_Browser.append("Connected to device")
            self.stage_connected = True
        else:
            self.ui.stage_status_Browser.append("Failed to connect to device")

    def close_connection(self):
        """Close the connection to the stage
        """
        self.stage.disconnect()
        if not self.stage.gsc02_device.is_open:
            self.ui.stage_status_Browser.append("Connection closed")
            self.stage_connected = False
        else:
            self.ui.stage_status_Browser.append("Failed to close connection")

    def get_stage_position(self):
        """Get the current position of the stage
        """
        if self.stage.ready_to_move:
            self.ui.stage_status_Browser.append("Device is currently moving. Please wait or stop the process.")
            return
        data = self.stage.check_position_command()
        if data == -1:
            self.ui.stage_status_Browser.append(self.stage.device_message)
            return
        self.ui.position_browser.append(f"Device at position in pulses: {data}")
        self.ui.position_browser.append(f"Device at position in ps: {gsc_functions.pulses_to_pico(data)}")

    def goto_position(self):
        """Move the stage to the specified position
        """
        if self.stage.ready_to_move:
            self.ui.stage_status_Browser.append("Device is currently moving. Please wait or stop the process.")
            return
        position_in_ps = self.ui.goto_position_text_input.toPlainText()
        # Check if the input is a valid number
        try:
            position_in_ps = float(position_in_ps)
        except ValueError:
            self.ui.stage_status_Browser.append("Invalid input")
            return
        # Check if the input is within the range of the stage
        if 0 <= position_in_ps < 662.8:
            position_in_pulse = gsc_functions.pico_to_pulses(position_in_ps)
            self.stage.move_to_position(position_in_pulse)
            self.ui.stage_status_Browser.append(self.stage.device_message)
        else:
            self.ui.stage_status_Browser.append("Invalid position input. Please enter a value between 0 and 662.8 ps")
        # self.get_stage_position()

    def confirm_stage_parameters_input(self):
        """Confirm the input parameters for the stage
        """
        self.input_step_waiting_time()
        start_point = self.ui.start_position_input.toPlainText()

        end_point = self.ui.stop_position_input.toPlainText()

        step_size = self.ui.step_size_input.toPlainText()

        check_code, check_message = self.stage.check_point(start_point, end_point, step_size)

        if check_code == 0:
            if self.change_save_filename() == 0:
                self.ui.stage_status_Browser.append(check_message)
                self.ui.start_position_label.setText(f"Start Point: {self.stage.start_point}")
                self.ui.stop_position_label.setText(f"Stop Point: {self.stage.end_point}")
                self.ui.step_size_label.setText(f"Step Size: {self.stage.step_size}")
                self.ui.total_steps_label.setText(f"Total Steps: {self.stage.remaining_steps}")
                self.ui.remaining_steps_label.setText(f"Remaining Steps: {self.stage.remaining_steps}")
                self.ui.filename_label.setText(f"Filename: {self.plot_data.filename}")
                return 0
            else:
                self.ui.spec_status.append("Please enter a valid filename.")
                return -1

        elif check_code == -1:
            # not valid input
            self.ui.stage_status_Browser.append(check_message)
            return -1
        else:
            self.ui.stage_status_Browser.append("Error, please check the input parameters.")
            return -1

    def start_stepping(self):
        """Start the stepping process
        """
        if not self.stage_connected:
            self.ui.stage_status_Browser.append("Please connect to the stage first.")
            return
        if not self.spectrometer_connected:
            self.ui.spec_status.append("Please connect the spectrometer first.")
            return
        if self.confirm_stage_parameters_input() == 0:
            # check if the device reach the start point
            self.check_position_retries = 0
            self.ui.stage_status_Browser.append("Checking device position...")
            self.position_check_timer.start(2000)
        else:
            self.ui.stage_status_Browser.append("Please check the input parameters")
            return

    def stop_stepping(self):
        """Stop the stepping process
        """
        self.ui.stage_status_Browser.append("Stop stepping")
        self.stage.ready_to_move = False
        self.stage_started = False
        self.auto_save()
        pass

    def check_device_position(self):
        """Check if the device has reached the start point"""
        current_position = self.stage.check_position_command()
        start_position = gsc_functions.pico_to_pulses(self.stage.start_point)

        if current_position == start_position:
            self.position_check_timer.stop()
            self.ui.stage_status_Browser.append("Device reached start point. Starting stepping process...")
            self.thread, message = self.stage.start_threaded_stepping(self.signals)
            self.ui.stage_status_Browser.append(message)
            self.stage_started = True
            self.plot_data.clear_cache()
            self.plot_data.row_count = 0
        else:
            self.check_position_retries += 1
            self.ui.stage_status_Browser.append("Device not at start point. Moving to start point...")

            if self.check_position_retries >= self.max_retries:
                self.position_check_timer.stop()
                self.ui.stage_status_Browser.append("Failed to reach the start point. Please check the device.")

    def input_integration_time(self):
        """(No use)Get the integration time input from the user
        """
        pass
        # integration_time = self.ui.integration_time_input.toPlainText()
        # try:
        #     integration_time = int(integration_time)
        # except ValueError:
        #     self.ui.spec_status.append("Invalid input. Please enter a valid integer.")
        #     return
        # if 900 >= integration_time >= 1:
        #     self.integration_time = integration_time
        #     self.ui.spec_status.append(f"Integration time set to {integration_time} ms.")
        #     self.ui.integration_time_label.setText(f"Integration time: {integration_time} ms")
        # else:
        #     self.ui.spec_status.append("Invalid input. Please enter a value between 1 and 900.")
        #     self.ui.integration_time_label.setText(f"Integration time: {self.integration_time} ms")

    def input_step_waiting_time(self):
        """Get the step waiting time input from the user
        """
        step_waiting_time = self.ui.waittime_input.toPlainText()
        if step_waiting_time == "":
            return # No input

        try:
            step_waiting_time = float(step_waiting_time)
        except ValueError:
            self.ui.spec_status.append("Invalid input. Please enter a valid integer.")
            return
        if 10 >= step_waiting_time > 0:
            self.stage.waiting_time = step_waiting_time + (self.integration_time*0.001 + 0.05)
            self.ui.stage_status_Browser.append(f"Step waiting time set to {self.stage.waiting_time} s.")
            self.ui.waiting_time_label.setText(f"Step waiting time: {self.stage.waiting_time} s")
            print(f"Step waiting time: {self.stage.waiting_time}")
        else:
            self.ui.stage_status_Browser.append("Invalid input. Please enter a value between 0 and 10.")
            self.ui.waiting_time_label.setText(f"Step waiting time: {self.stage.waiting_time} ms")
            print(f"Step waiting time: {self.stage.waiting_time}")

    def export_csv(self):
        """Prompt user to choose a file location to save the CSV
        """
        if self.stage_started:
            self.ui.stage_status_Browser.append("Please stop the stage before exporting the data.")
            return
        elif self.plotting_started:
            self.ui.spec_status.append("Please stop the spectrometer update before exporting the data.")
            return
        elif not self.mono_stop_flag.is_set():
            self.mono_and_power_meter_log("Please stop the monochromator scan before exporting the data.")
            return
        else:
            directory = QFileDialog.getSaveFileName(
                self,
                "Save CSV",
                "",
                "CSV Files (*.csv);;All Files (*)"
            )
            if directory:
                self.file.manual_save_file(directory[0])
                self.mono_and_power_meter_log(f"Data saved to {directory[0]}")
            else:
                self.mono_and_power_meter_log("Data export canceled.")

    def auto_save(self):
        """(No use)Save the data at a different location
        """
        pass
        # self.plot_data.auto_save()

    def start_continuous_update(self):
        """(No use)Start continuously updating the plot."""
        # if not self.spectrometer_connected:
        #     self.ui.spec_status.append("Please connect the spectrometer first.")
        #     return
        # if self.stage_started:
        #     self.ui.spec_status.append("Please stop the stage before updating the spectrometer.")
        #     return
        # if self.plotting_started:
        #     self.ui.spec_status.append("Spectrometer update already started.")
        #     return
        # if self.spectrometer_connected:
        #     self.plotting_timer.start(self.plot_update_interval)  # Adjust the interval (in milliseconds) as needed
        #     self.plotting_started = True
        pass

    def stop_continuous_update(self):
        """(No use) Stop continuously updating the plot."""
        # if self.plotting_started:
        #     self.plotting_timer.stop()
        #     self.plotting_started = False
        #     self.ui.spec_status.append("Spectrometer update stopped.")
        #     return
        # else:
        #     self.ui.spec_status.append("Spectrometer update not started.")
        pass

    def change_save_location(self):
        """Change save file direction"""
        new_dir = QFileDialog.getExistingDirectory(
            self,
            "Select Save Directory",
            ""
        )
        if new_dir:
            self.file.change_saved_location(new_dir)
            print(f"Save directory changed to {self.file.saved_location}")
            self.ui.file_location_label.setText(f"{new_dir}")
        else:
            print("Save location change canceled")

    def toggle_palette(self):
        """Change GUI color mode"""
        if self.is_dark_mode:
            QApplication.instance().setPalette(get_light_palette())
            self.ui.centralwidget.setStyleSheet("background-color: white;")
            self.ui.menubar.setStyleSheet("""
                        QMenuBar {
                            background-color: white;
                            color: black;
                        }
                        QMenuBar::item {
                            background-color: white;
                            color: black;
                        }
                        QMenuBar::item:selected {
                            background-color: rgb(230, 230, 230);
                            color: black;
                        }
                        QMenuBar::item:pressed {
                            background-color: rgb(200, 200, 200);
                            color: black;
                        }
                        QMenu {
                            background-color: white;
                            color: black;
                        }
                        QMenu::item {
                            background-color: white;
                            color: black;
                        }
                        QMenu::item:selected {
                            background-color: rgb(230, 230, 230);
                            color: black;
                        }
                        QMenu::item:pressed {
                            background-color: rgb(200, 200, 200);
                            color: black;
                        }
                    """)
        else:
            QApplication.instance().setPalette(get_dark_palette())
            self.ui.centralwidget.setStyleSheet("background-color: rgb(35, 35, 35);")
            self.ui.menubar.setStyleSheet("""
                        QMenuBar {
                            background-color: rgb(53, 53, 53);
                            color: white;
                        }
                        QMenuBar::item {
                            background-color: rgb(53, 53, 53);
                            color: white;
                        }
                        QMenuBar::item:selected {
                            background-color: rgb(75, 75, 75);
                            color: white;
                        }
                        QMenuBar::item:pressed {
                            background-color: rgb(100, 100, 100);
                            color: white;
                        }
                        QMenu {
                            background-color: rgb(53, 53, 53);
                            color: white;
                        }
                        QMenu::item {
                            background-color: rgb(53, 53, 53);
                            color: white;
                        }
                        QMenu::item:selected {
                            background-color: rgb(75, 75, 75);
                            color: white;
                        }
                        QMenu::item:pressed {
                            background-color: rgb(100, 100, 100);
                            color: white;
                        }
                    """)
        self.is_dark_mode = not self.is_dark_mode

    def change_save_filename(self):
        """Save user input filename.
        """
        new_file_name = self.ui.filenam_input.toPlainText()
        if new_file_name == "":
            self.mono_and_power_meter_log("Please enter a valid filename.")
            return -1
        else:
            print(f"Filename changed to {new_file_name}")
            self.file.change_file_name(new_name=new_file_name)
            self.mono_and_power_meter_log(f"Filename changed to {new_file_name}")
            self.ui.current_filename_label.setText(f"{self.file.file_name}")
            return 0

    def close_spectrometer(self):
        """(No use)call the close_device method from the spectrometer class
        """
        pass
        # if self.spectrometer_connected:
        #     self.plot_data.spectrometer.close_device()
        #     self.spectrometer_connected = False
        #     self.ui.spec_status.append(f"{self.plot_data.spectrometer.device_handle} closed successfully.")
        # else:
        #     self.ui.spec_status.append("No spectrometer connected.")

    def closeEvent(self, event):
        """
        Override the close event to ensure the device is properly disconnected before the application exits.
        """
        # Check if the device is connected and then disconnect
        if self.stage.gsc02_device and self.stage.gsc02_device.is_open:
            self.stage.disconnect()
            print("Device disconnected successfully.")
        # Close mono while exiting the GUI:
        if self.mono.device_connected:
            self.mono.close_device()
            self.mono_and_power_meter_log("Monochromator closed.")
        # disconnect power meter if connected
        if self.power_meter.device_connected:
            self.power_meter.disconnect_device()
            self.mono_and_power_meter_log("Powermeter closed.")

        # Prompt user to save data file or not:
        reply = QMessageBox.question(
            self,
            'Message',
            "Do you want to save your data before exiting?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel
        )
        if reply == QMessageBox.StandardButton.Yes:
            # Stop the power meter timer if it's running
            if hasattr(self, 'power_timer') and self.power_timer.isActive():
                self.power_timer.stop()
            # Export the data to CSV and close ui
            self.export_csv()
            event.accept()
        elif reply == QMessageBox.StandardButton.No:
            # Stop the power meter timer if it's running
            if hasattr(self, 'power_timer') and self.power_timer.isActive():
                self.power_timer.stop()
            # Close ui without saving
            event.accept()
        else:
            event.ignore()

    def test_function(self):
        """for testing purpose"""

        print("function executed.")
        self.start_motor_status_timer()

    def test_function_2(self):
        """for testing purpose"""
        print("function 2 executed.")
        self.ui_read_power_meter()

    def update_step_display(self):
        """update wavelength stepsize via wl spinbox controlled by spinbox signal"""
        if self.min_resolution is None:
            self.ui.stepsize_mono_pos_label.setText("N/A")
            return
        multiplier = self.ui.mono_wl_spinbox.value()
        wl_step = multiplier * self.min_resolution
        self.ui.stepsize_mono_pos_label.setText(f"{wl_step:.5f}")

    def load_mapping_and_resolution(self, filepath="mapping.json"):
        """Load step-to-wavelength mapping and calculate resolution."""
        if os.path.exists(filepath):
            with open(filepath, "r") as f:
                mapping = json.load(f)
            a = round(float(mapping["a"]), 5)  # round to 5 decimals
            b = float(mapping["b"])
            self.min_resolution = abs(a)  # nm per step
            self.mapping_exists = True
            self.mapping_coefficients = (a, b)
            self.ui.start_mono_pos_label.setText(f">={self.mapping_coefficients[1]}")
            self.ui.end_mono_pos_label.setText(f"<=1700")
            print(f"Loaded mapping: wavelength = {self.mapping_coefficients[0]} * step + {self.mapping_coefficients[1]}")
            print(f"Minimum resolution: {self.min_resolution} nm/step")
        else:
            self.min_resolution = None
            self.mapping_exists = False
            self.mapping_coefficients = (None, None)
            self.ui.start_mono_pos_label.setText(">=-250000")
            self.ui.end_mono_pos_label.setText("<=750000")

    def toggle_input_mode(self, use_wavelength):
        """toggle step size from using steps (textbox) or wavelength (spinbox) as input"""
        if use_wavelength:
            self.ui.mono_wl_spinbox.setVisible(True)
            self.ui.mono_stepsize_input.setVisible(False)
        else:
            self.ui.mono_wl_spinbox.setVisible(False)
            self.ui.mono_stepsize_input.setVisible(True)

    def initialize_ui_mode(self):
        """init ui to using step mode or wavelength mode and load mapping params if json exists"""
        self.mapping_exists = os.path.exists("mapping.json")
        if self.mapping_exists:
            self.ui.unit_label.setText("nm")
            self.ui.unit_label_2.setText("nm")
            self.ui.unit_label_3.setText("nm")
            self.ui.unit_label_4.setText("nm")

            self.toggle_input_mode(use_wavelength=True)
            self.load_mapping_and_resolution()
            self.ui.mono_range_mode_label.setText(f"Wavelength Mode\nResolution: {self.mapping_coefficients[0]} nm/step ")
            self.ui.position_limit_label.setText(f"{self.mapping_coefficients[1]}nm <= wl <= 1700nm")
        else:
            self.ui.mono_range_mode_label.setText("Step Mode")
            self.ui.unit_label.setText("step")
            self.ui.unit_label_2.setText("step")
            self.ui.unit_label_3.setText("step")
            self.ui.unit_label_4.setText("step")
            self.toggle_input_mode(use_wavelength=False)
            self.ui.position_limit_label.setText("-250K <= step <= 750K")

    def validate_mono_parameters(self, step_start, step_end, step_size, test_num):
        """validate monochromator parameters to fit within safety limits"""
        if step_start < 0 or step_end < 0:
            self.mono_and_power_meter_log("Start and end positions must be non-negative.")
            return False
        if step_size <= 0:
            self.mono_and_power_meter_log("Step size must be positive.")
            return False
        if test_num <= 0:
            self.mono_and_power_meter_log("Test cycles must be positive.")
            return False
        if step_start > step_end:
            self.mono_and_power_meter_log("Start position cannot be greater than end position.")
            return False
        if step_end > 250000:
            self.mono_and_power_meter_log("End position must be 250000 or less.")
            return False
        return True

    def validate_x_values(self):
        """Check that x_values are all integers within [-250000, 750000]"""
        if not hasattr(self, "x_values"):
            self.mono_and_power_meter_log("x_values not defined.")
            return False

        invalid = [x for x in self.x_values if not isinstance(x, int) or x < -250000 or x > 750000]

        if invalid:
            self.mono_and_power_meter_log(f"Invalid x_values: {invalid}")
            return False

        return True

    # todo: convert wl inputs into step
    def get_scan_parameters(self) -> bool:
        """Unified interface to read and validate scan parameters (step or wavelength)."""
        # handles test cycles first
        try:
            test_num = int(self.ui.mono_test_cycle_input.toPlainText())
            if test_num <= 0:
                self.mono_and_power_meter_log("Test cycles must be positive.")
                return False
        except ValueError:
            self.mono_and_power_meter_log("Please enter a valid number for test cycles.")
            return False
        # Handle wavelength mode
        if self.mapping_exists:

            try:
                wl_start = float(self.ui.mono_start_pos_input.toPlainText())
                wl_end = float(self.ui.mono_end_pos_input.toPlainText())
                multiplier = self.ui.mono_wl_spinbox.value()  # Already validated to be > 0
            except ValueError:
                self.mono_and_power_meter_log("Please enter valid numbers for wavelength input.")
                return False

            if wl_start > wl_end:
                self.mono_and_power_meter_log("Wavelength start cannot be greater than end.")
                return False

            # Get mapping coefficients
            a, b = self.mapping_coefficients
            if a is None:
                self.mono_and_power_meter_log("Mapping coefficients not loaded.")
                return False

            # turn multiplier into step size in wl
            wl_step = multiplier * self.min_resolution
            # Calculate start and end steps
            wavelengths_raw = np.arange(wl_start, wl_end + wl_step, wl_step)
            print(f"Raw wavelengths: {wavelengths_raw}")
            steps_rounded = [round((wl - b) / a) for wl in wavelengths_raw]

            # remove duplicates and sort to a new list
            unique_steps = sorted(set(steps_rounded))

            # from steps to wavelengths to ensure correct mapping
            wavelengths = [a * s + b for s in unique_steps]

            # check if steps are within range
            if any(step < -250000 or step > 750000 for step in unique_steps):
                self.mono_and_power_meter_log("Computed step out of range (-250000 to 750000).")
                return False

            # save to attributes
            self.x_values = unique_steps
            # validate the x_values
            if not self.validate_x_values():
                return False
            # save wavelengths
            self.mono_wavelengths = wavelengths
            self.test_num = test_num
            # set the labels in the GUI:
            self.set_mono_parameters_labels(wavelengths[0], wavelengths[-1], wl_step, test_num)
            # testing
            print(f"Computed steps: {self.x_values}")
            print(f"Computed wavelengths: {self.mono_wavelengths}")

            return True
        # Handle step mode
        else:

            try:
                step_start = int(self.ui.mono_start_pos_input.toPlainText())
                step_end = int(self.ui.mono_end_pos_input.toPlainText())
                step_size = int(self.ui.mono_stepsize_input.toPlainText())
            except ValueError:
                self.mono_and_power_meter_log("Please enter valid numbers for step input.")
                return False

            if not self.validate_mono_parameters(step_start, step_end, step_size, test_num):
                return False

            self.x_values = list(range(step_start, step_end + 1, step_size))
            # validate the x_values
            if not self.validate_x_values():
                return False
            # wl not available
            self.mono_wavelengths = []
            self.test_num = test_num
            # set the labels in the GUI:
            self.set_mono_parameters_labels(step_start, step_end, step_size, test_num)

            print(f"Computed steps: {self.x_values}")
            print(f"Computed wavelengths: {self.mono_wavelengths}")
            return True
# todo: add send motor to specific position function

    # mono scan function:
    def mono_scan(self):
        """Scan through the mono with powermeter"""
        # Check if devices are connected return if not connected
        if not (self.mono.device_connected and self.power_meter.device_connected):
            self.mono_and_power_meter_log("Device not connected.")
            return

        # If device connected then check if parameters are valid
        if self.mono.device_connected and self.power_meter.device_connected:
        # Check if scan parameters are valid if not return
            if not self.get_scan_parameters():
                return
#----------------------------------------------------------------------------------------------------
            # # accquire the parameters from the user input
            # try:
            #     step_start = int(self.ui.mono_start_pos_input.toPlainText())
            #     step_end = int(self.ui.mono_end_pos_input.toPlainText())
            #     step_size = int(self.ui.mono_stepsize_input.toPlainText())
            #     test_num = int(self.ui.mono_test_cycle_input.toPlainText())
            # except ValueError:
            #     self.mono_and_power_meter_log("Please enter valid numbers.")
            #     return
            # # todo: implement a check input
            # if not self.validate_mono_parameters(step_start, step_end, step_size, test_num):
            #     return
            # # set the labels in the GUI:
            # self.set_mono_parameters_labels(step_start, step_end, step_size, test_num)

            # # Generate the x axis list using range
            # self.x_values = list(range(step_start, step_end, step_size))
            # if self.x_values[-1] != step_end:
            #     self.x_values.append(step_end)
            # print(self.x_values)
            # # todo: use wavelength to input if json exist

            # -----------mapping mono step to wavelength----------------
            # if os.path.exists('mapping.json'):
            #     with open('mapping.json', 'r') as f:
            #         mapping = json.load(f)
            #
            #     a = mapping["a"]
            #     b = mapping["b"]
            #
            #     # steps to mono_wavelengths
            #     self.mono_wavelengths = [a * x + b for x in self.x_values]
            #
            #     print("Wavelengths:", self.mono_wavelengths)
            # else:
            #     print("mapping.json not found. Skipping wavelength calculation.")
# ------------------------------------------------------------

            # get the file name from GUI:
            self.change_save_filename()

            # get the power meter unit:
            self.power_meter.get_unit()
            power_meter_unit = self.power_meter.device_unit
            # set the power meter unit label in the GUI:
            self.ui.powermeter_unit_label.setText(f"{power_meter_unit}")

            # double check the parameters are correct range
            invalid_steps = [s for s in self.x_values if s < -250000 or s > 750000]
            if invalid_steps:
                self.mono_and_power_meter_log(f"Invalid steps detected: {invalid_steps}")
                return

            # init data file:
            self.file.init_cache(["mono position", f"powermeter unit: {power_meter_unit}"] + self.x_values)
            # set the wavelengths row if mono_wavelengths exist:
            if self.mono_wavelengths:
                wl_row = [" ", "wavelength (nm)"] + [f"{wl:.4f}" for wl in self.mono_wavelengths]
                self.file.append_row(wl_row)

            # clear the stop flag and set the mono scan loop to running:
            self.mono_stop_flag.clear()
            self.mono_and_power_meter_log("Monochromator scan started.")

            # start the mono scan loop:
            for test in range(self.test_num):
                # stop the loop:
                if self.mono_stop_flag.is_set():
                    break
                print(f"Test {test}")
                # update remaining test label:
                self.update_monoscan_remaintest_signal.emit(self.test_num - test)
                # initialize y list to all zero for plotting function to work properly:
                self.y_values = [0] * len(self.x_values)
                # move to start position:
                current_pos = self.mono.get_motor_position()
                move_steps = self.x_values[0] - current_pos
                print(f"Move steps: {move_steps}")
                self.mono.move_motor_relative(move_steps)
                # ------------------------------------------
                # todo: implement a check timer to check the position of the motor try motor busy: (need verify)
                for _ in range(20):
                    # motor busy check loop (the scan is in a working thread so non-blocking to UI):
                    if self.mono_stop_flag.is_set():
                        # cloes scan update ui and save the file:
                        self.update_monoscan_remaintest_signal.emit(0)
                        self.file.auto_save_file()
                        return
                    status = self.mono.get_motor_status()
                    print(f"Motor status: {status}")
                    # Check if the motor is idle, error, or disconnected
                    if status == 'idle':
                        break
                    elif status in ('error', 'disconnected'):
                        self.mono_and_power_meter_log("Motor status read error or disconnected. Stopping scan.")
                        self.mono_stop_flag.set()
                        self.update_monoscan_remaintest_signal.emit(0)
                        self.file.auto_save_file()
                        return
                    time.sleep(1)
                else:
                    # If the loop completes without breaking, it means the motor is still busy (timeout)
                    self.mono_and_power_meter_log("Timeout waiting for motor idle.")
                    self.mono_stop_flag.set()

                    # cloes scan update ui and save the file:
                    self.update_monoscan_remaintest_signal.emit(0)
                    self.file.auto_save_file()

                    return
# todo: add safety check for motor position
                # ------------------------------------------
                motor_pos_cur = self.x_values[0] # simulation of motor
                for index, next_pos in enumerate(self.x_values):
                    # stop the loop:
                    if self.mono_stop_flag.is_set():
                        break
                    print(f"Step: {index}")
                    # move motor:
                    motor_move = next_pos - motor_pos_cur
                    # safety check for motor to move only towards the end position:
                    if motor_move < 0:
                        self.mono_and_power_meter_log(
                            f"Aborting scan: motor would move backwards ({motor_move}) at index {index}."
                        )
                        self.mono_stop_flag.set()
                        # cloes scan update ui and save the file:
                        self.update_monoscan_remaintest_signal.emit(0)
                        self.file.auto_save_file()
                        return
                    # move the motor relative to the current position:
                    self.mono.move_motor_relative(motor_move)
                    # simulation of motor behavior:
                    print(f"motor move {motor_move}")
                    motor_pos_cur += motor_move
                    print(f"motor at {motor_pos_cur}")
                    # power meter get intensity and store it to y value list:
                    print(f"power meter get intensity at {motor_pos_cur}.")

                    # todo: add sample times to even out the power meter reading.(need verify)
                    self.y_values[index] = self.average_power_reading(samples=5, delay=0.05)

                    # ------------------------------
                    # self.y_values[index] = float(self.power_meter.read_data())
                    # self.y_values[index] = motor_pos_cur

                    # send update plot signal to main thread:
                    self.update_powermeter_plot_signal.emit()
                    # send update mono remain step tp main thread:
                    self.update_monoscan_remainstep_signal.emit(len(self.x_values)-index)
                    # prevent mono to overload:
                    time.sleep(0.5)

                self.update_monoscan_remainstep_signal.emit(0)
                # timestamp (YYYY-MM-DD HH:MM:SS）
                timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                # append the data to the file:
                self.file.append_row([timestamp,f"Test: {test+1}"]+self.y_values)
                time.sleep(0.05)

            # update remaining mono scan test:
            self.update_monoscan_remaintest_signal.emit(0)
            # autosave data chche with timstamp:
            self.file.auto_save_file()
            # set the mono scan loop to set to indicate scan finished:
            self.mono_stop_flag.set()
            #
            self.mono_and_power_meter_log("Scan finished.")
        else:
            self.mono_and_power_meter_log("Device not connected.")

    def average_power_reading(self, samples=5, delay=0.05) -> float:
        """Read power meter data multiple times and return the average.
        :param samples: Number of samples to read
        :param delay: Delay between readings in seconds
        :return: Average power reading or 0.0 if no valid readings"""
        readings = []
        for _ in range(samples):
            try:
                val = float(self.power_meter.read_data())
                readings.append(val)
            except Exception as e:
                print(f"Power read error: {e}")
            time.sleep(delay)
        return sum(readings) / len(readings) if readings else 0.0

    def ultimate_stop(self):
        """Force stop motor and scan thread immediately."""
        self.mono_and_power_meter_log("Ultimate stop.")
        print("Ultimate stop.")
        print(f"Stop flag set: {self.mono_stop_flag.is_set()}")
        self.mono_stop_flag.set()
        print(f"Stop flag set: {self.mono_stop_flag.is_set()}")
        # 1. Force stop the motor hardware
        self.mono.motor_stop()

        # 2. Set stop flag for the scan thread
        if not self.mono_stop_flag.is_set():
            self.mono_stop_flag.set()

        # 3. Join scan thread only if we're not in it
        if hasattr(self, 'thread') and self.thread.is_alive():
            if threading.current_thread() != self.thread:
                self.thread.join()

        # 4. Notify in GUI
        self.mono_and_power_meter_log("Ultimate stop: motor and scan forcibly stopped.")

    def start_mono_scan(self):
        self.thread = threading.Thread(target=self.mono_scan)
        self.thread.start()

    def stop_mono_scan(self):
        if not self.mono_stop_flag.is_set():
            self.mono_stop_flag.set()
            # No self thread.join() here, as it will block the UI.
            if threading.current_thread() != self.thread:
                self.thread.join()
            self.mono_and_power_meter_log("Monochromator scan stopped.")
        else:
            self.mono_and_power_meter_log("Monochromator scan already stopped.")

    def set_mono_parameters_labels(self, start, end, step, test):
        self.ui.start_mono_pos_label.setText(f"{start}")
        self.ui.end_mono_pos_label.setText(f"{end}")
        self.ui.stepsize_mono_pos_label.setText(f"{step}")
        self.ui.test_cycles_label.setText(f"{test}")

    def prompt_initmono_at_start(self):
        """
        Create a message box to prompt user to initilize mono if needed"""
        # todo: check if working
        msg_box = QMessageBox()
        msg_box.setWindowTitle("First Time Initialization?")
        msg_box.setText("If first time power on the monochromator, please initialize the motor.\nStart initialization?")
        msg_box.setIcon(QMessageBox.Icon.Question)
        msg_box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        msg_box.setDefaultButton(QMessageBox.StandardButton.No)

        # Execute the message box and capture the response
        response = msg_box.exec()

        if response == QMessageBox.StandardButton.Yes:
            self.initialize_motor_with_prompt()

    def initialize_motor_with_prompt(self):
        """pop up message box to confrim the init mono process"""
        reply = QMessageBox.question(
            self,
            "Confirm Initialization",
            "Are you sure you want to initialize the motor?\nThis process will take 100 seconds.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:

            # todo: make init into another thread (solved, check if working)
            init_thread = threading.Thread(target=self.mono.init_motor)
            init_thread.start()

    def show_initialization_dialog(self):
        """Show a modal dialog with a countdown for motor initialization and disable GUI function for 100s."""
        print("init triggerd.")
        # todo: the for loop will bloock the ui, need to fix it by sending signal to kill the message box while the countdown continues.(done check if it works)
        self.msg_box = QMessageBox(self)
        self.msg_box.setWindowTitle("Initializing Motor")
        self.msg_box.setText("The motor is initializing, please wait...")
        self.msg_box.setStandardButtons(QMessageBox.StandardButton.NoButton)
        self.msg_box.setModal(False)  # Make the dialog modal
        self.msg_box.show()
        self.countdown = 100
        # start the countdown:
        self.mono_init_timer.start(1000)

    def update_mono_init_dialog_countdown(self):
        """Update the countdown in the message box."""
        self.msg_box.setText(f"Initializing... {self.countdown} seconds remaining")
        self.countdown -= 1
        if self.countdown <= 0:
            self.mono_init_timer.stop()
            self.msg_box.accept()
            print("init done.")

    def close_mono_init_dialog(self):
        """Close the initialization dialog."""
        self.mono_init_timer.stop()
        self.msg_box.accept()

    def adjust_mono_slit(self):

        slit_selection = self.ui.mono_slit_select_comboBox.currentText()
        print(slit_selection)
        slit_width = self.ui.mono_slit_size_select_spinBox.value()
        if slit_selection == "Entrance":
            # slit number 0 = entrance slit:
            slit_num = 0
            # send slit command
            self.mono.slit_control(slit_num = slit_num, width=slit_width)
            print("Slit at entrance")
            print(f'slit width set to {slit_width}')
        elif slit_selection == "Exit":
            # slit number 3 for exit slit:
            slit_num = 3
            # send slit command:
            self.mono.slit_control(slit_num=slit_num, width=slit_width)
            print("Slit at exit.")
            print(f'slit width set to {slit_width}')
        else:
            print("unknown.")

    def mono_slit_label_set_text(self):
        """setting up mono slit width label by signal emitted from slit control command."""

        slit_selection = self.ui.mono_slit_select_comboBox.currentText()
        print(slit_selection)
        slit_width = self.ui.mono_slit_size_select_spinBox.value()
        if slit_selection == "Entrance":
            self.ui.entrance_slit_size_label.setText(f'{slit_width}')
            print(f'slit width {self.mono.check_slit_position(0)}')
        elif slit_selection == "Exit":
            self.ui.exit_slit_size_label.setText(f'{slit_width}')
            print(f'slit width {self.mono.check_slit_position(3)}')
        else:
            self.mono_and_power_meter_log("Unknown error")
            print("unknown.")

    def mono_remaining_step(self, remain_steps):
        print(f"step remaing:{remain_steps}")
        self.ui.mono_scan_remaing_step_label.setText(f"{remain_steps}")


    def mono_remaining_test(self, remain_test):
        print(f"test remaining:{remain_test}")
        self.ui.mono_scan_remaing_test_label.setText(f"{remain_test}")

    def check_mono_program_state_ui(self):
        """Check the status of the monochromator program and update the UI label."""
        mono_state, message = self.mono.check_device_status()
        self.ui.mono_program_state_label.setText(f"{mono_state}")
        self.mono_and_power_meter_log(message)

    def mono_enter_main_program_ui(self):
        """Enter the main program of the monochromator."""
        self.mono.start_main_program()
        QTimer.singleShot(100, self.check_mono_program_state_ui)

    def set_mono_pos_label(self):
        """Set the monochromator position label query the current motor position."""
        # if not self.mono.device_connected:
        #     self.mono_and_power_meter_log("Mono not connected.")
        #     return
        # Get mono motor position:
        mono_pos = self.mono.get_motor_position()
        # for testing purpose----------------:
        # mono_pos = random.randint(-250000, 750000)
        # -----------------------------------
        # Check if mapping exists to convert step to wavelength
        if self.mapping_exists:
            a, b = self.mapping_coefficients
            if a is None:
                self.mono_and_power_meter_log("Mapping coefficients not loaded.")
                return
            # Convert current step position to wavelength and display
            mono_wavelength = mono_pos * a + b
            self.ui.mono_pos_label.setText(f"{mono_pos} ({mono_wavelength:.4f} nm)")
        # display step position if no mapping exists
        else:
            self.ui.mono_pos_label.setText(f"{mono_pos}")

# todo: add update mono position
    def mono_goto_button_clicked(self):
        """Handle user clicking 'Goto' to move motor to specific step."""
        if not self.mono.device_connected:
            self.mono_and_power_meter_log("Mono not connected.")
            return

        # if mapping exists, convert input wavelength value to step
        if self.mapping_exists:
            a, b = self.mapping_coefficients
            if a is None:
                self.mono_and_power_meter_log("Mapping coefficients not loaded.")
                return
            # take input wavelength from the text box into float
            try:
                input_text = self.ui.mono_pos_input.toPlainText()
                input_value = float(input_text)
            except ValueError:
                self.mono_and_power_meter_log("Please enter a valid number.")
                return
            # convert input wavelength value to nearest step
            position = round((input_value - b) / a)
            actual_wavelength = a * position + b
            self.mono_and_power_meter_log(f"Converted nearest wavelength {actual_wavelength:.4f} nm to step {position}")

        # if no mapping exists, take input step value from the text box
        else:
            try:
                position = int(self.ui.mono_pos_input.toPlainText())
                self.mono_and_power_meter_log(f"Mono goes to position: {position}")
            except ValueError:
                self.mono_and_power_meter_log("Please enter a valid integer for motor position.")
                return

        # if position within range send motor to absolute position
        if isinstance(position, int) and -250000 <= position <= 750000:
            try:
                # Get current position of the motor
                current_pos = self.mono.get_motor_position()
                move_amount = position - current_pos
                self.mono_and_power_meter_log(f"Moving motor from {current_pos} to {position} (Δ = {move_amount})")
                # Move motor relative to current position
                self.mono.move_motor_relative(move_amount)
                # QTimer to update the position label after moving
                # todo: need verify
                self.start_motor_status_timer()
            except Exception as e:
                self.mono_and_power_meter_log(f"Failed to move motor: {e}")
        else:
            self.mono_and_power_meter_log("Target step must be between -250000 and 750000.")
            return

    def ui_check_motor_limit(self):
        """Check if the motor is within limits and log the result."""
        self.mono_and_power_meter_log("Check Mono motor limits...")
        if not self.mono.device_connected:
            self.mono_and_power_meter_log("Mono not connected.")
            return
        msg = self.mono.motor_limit_check()
        self.mono_and_power_meter_log(msg)

    def ui_check_motor_status(self):
        """Check the motor status and log it."""
        self.mono_and_power_meter_log("Check Mono motor status...")
         # Check if the device is connected
        if not self.mono.device_connected:
            self.mono_and_power_meter_log("Mono not connected.")
            return
        status = self.mono.get_motor_status()
        print(f"Motor status: {status}")
        self.mono_and_power_meter_log(f"[Motor Status] {status}")

# todo: add power meter readings display (need verify)
    def ui_read_power_meter(self):
        """Read power meter data and display it in the GUI."""
        # Check if the power meter is connected
        if not self.power_meter.device_connected:
            return
        # Check if the mono stop flag is set to prevent reading during scan
        if hasattr(self, "mono_stop_flag") and not self.mono_stop_flag.is_set():
            return
        # Attempt to read power meter data and handle any exceptions
        try:
            # Read power meter data and unit
            power_value = float(self.power_meter.read_data())
            power_unit = self.power_meter.device_unit
            # for testing purpose
            # power_value = random.uniform(1.40e-9, 15.0e-9)
            # power_unit = "W"
            # --------------------------------------

            # Display the power value and unit in the GUI
            self.ui.power_readings_lcdNumber.display(f"{power_value:.4e}")
            self.ui.power_readings_unit_label.setText(f"{power_unit}")

        except Exception as e:
            self.mono_and_power_meter_log(f"Failed to read power meter: {e}")
            return