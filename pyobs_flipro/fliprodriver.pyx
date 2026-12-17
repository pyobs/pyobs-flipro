# distutils: language = c

from collections import namedtuple
from enum import Enum
from typing import Tuple, List, Optional
from cpython.unicode cimport PyUnicode_FromWideChar
from libc.stdlib cimport malloc, free
from libc.string cimport memcpy, memset

import numpy as np
cimport numpy as np
np.import_array()


from pyobs_flipro.libflipro cimport *


cdef class DeviceInfo:
    cdef FPRODEVICEINFO obj
    def __init__(self, obj):
        self.obj = obj

    cdef str _decode(self, wchar_t* buf):
        # buf is a NUL-terminated wide string; decode it as such rather than as a narrow C string
        # (which would truncate at the zero padding byte after the first character)
        return PyUnicode_FromWideChar(buf, -1)

    @property
    def friendly_name(self):
        return self._decode(self.obj.cFriendlyName)

    @property
    def serial_number(self):
        return self._decode(self.obj.cSerialNo)

    @property
    def device_path(self):
        return self._decode(self.obj.cDevicePath)

    @property
    def conn_type(self):
        return "USB" if self.obj.eConnType == FPRO_CONNECTION_USB else "FIBRE"

    @property
    def vendor_id(self):
        return self.obj.uiVendorId

    @property
    def prod_id(self):
        return self.obj.uiProdId

    @property
    def usb_speed(self):
        return {
            FPRO_USB_FULLSPEED: "FULLSPEED",
            FPRO_USB_HIGHSPEED: "HIGHSPEED",
            FPRO_USB_SUPERSPEED: "SUPERSPEED"
        }[self.obj.eUSBSpeed]


class DeviceCaps:
    def __init__(self, obj):
        self.uiSize = obj["uiSize"]
        self.uiCapVersion = obj["uiCapVersion"]
        self.uiDeviceType = obj["uiDeviceType"]
        self.uiMaxPixelImageWidth = obj["uiMaxPixelImageWidth"]
        self.uiMaxPixelImageHeight = obj["uiMaxPixelImageHeight"]
        self.uiAvailablePixelDepths = obj["uiAvailablePixelDepths"]
        self.uiBinningsTableSize = obj["uiBinningsTableSize"]
        self.uiBlackLevelMax = obj["uiBlackLevelMax"]
        self.uiBlackSunMax = obj["uiBlackSunMax"]
        self.uiLowGain = obj["uiLowGain"]
        self.uiHighGain = obj["uiHighGain"]
        self.uiReserved = obj["uiReserved"]
        self.uiRowScanTime = obj["uiRowScanTime"]
        self.uiDummyPixelNum = obj["uiDummyPixelNum"]
        self.bHorizontalScanInvertable = obj["bHorizontalScanInvertable"]
        self.bVerticalScanInvertable = obj["bVerticalScanInvertable"]
        self.uiNVStorageAvailable = obj["uiNVStorageAvailable"]
        self.uiPreFrameReferenceRows = obj["uiPreFrameReferenceRows"]
        self.uiPostFrameReferenceRows = obj["uiPostFrameReferenceRows"]
        self.uiMetaDataSize = obj["uiMetaDataSize"]


cdef class FliProDriver:
    """Wrapper for the FLI driver."""

    cdef DeviceInfo _device_info
    cdef FPRODEVICEINFO _device
    cdef int32_t _handle

    @staticmethod
    def get_api_version() -> str:
        cdef LIBFLIPRO_API success
        cdef wchar_t[100] version
        cdef uint32_t length = 100

        memset(version, 0, sizeof(version))
        with nogil:
            success = FPROCam_GetAPIVersion(version, length)
        if success < 0:
            raise ValueError('Could not fetch API version.')
        # version is a wchar_t buffer; treat it as a NUL-terminated wide string rather than a
        # narrow C string, so multi-byte wchar_t code units (4 bytes on Linux) don't truncate
        # the result at the first zero padding byte after the first character
        return PyUnicode_FromWideChar(<wchar_t*>version, -1)

    @staticmethod
    def list_devices() -> List[DeviceInfo]:
        cdef FPRODEVICEINFO pDeviceInfo[10]
        cdef uint32_t pNumDevices = 10
        cdef LIBFLIPRO_API success

        # get list of cameras
        with nogil:
            success = FPROCam_GetCameraList(pDeviceInfo, &pNumDevices)
        if success < 0:
            raise ValueError('Could not fetch list of devices.')

        # return DeviceInfos
        devices = [DeviceInfo(pDeviceInfo[i]) for i in range(pNumDevices)]
        return devices

    def __init__(self, device_info: DeviceInfo):
        self._device_info = device_info
        self._device = device_info.obj
        self._handle = 0

    @property
    def device(self):
        return self._device_info

    def open(self):
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCam_Open(&self._device, &self._handle)
        if success < 0:
            raise ValueError('Could not open camera.')

    def close(self):
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCam_Close(self._handle)
        if success < 0:
            raise ValueError('Could not close camera.')

    def get_capabilities(self):
        cdef FPROCAP pCap
        cdef uint32_t pCapLength = sizeof(FPROCAP)
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetCapabilities(self._handle, &pCap, &pCapLength)
        if success < 0:
            raise ValueError('Could not fetch camera capabalities.')
        return DeviceCaps(pCap)

    def get_image_area(self) -> Tuple[int, int, int, int]:
        cdef uint32_t pColOffset, pRowOffset, pWidth, pHeight
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_GetImageArea(self._handle, &pColOffset, &pRowOffset, &pWidth, &pHeight)
        if success < 0:
            raise ValueError('Could not fetch image area.')
        return pColOffset, pRowOffset, pWidth, pHeight

    def set_image_area(self, col_offset, row_offset, width, height):
        cdef uint32_t col_c = col_offset
        cdef uint32_t row_c = row_offset
        cdef uint32_t width_c = width
        cdef uint32_t height_c = height
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_SetImageArea(self._handle, col_c, row_c, width_c, height_c)
        if success < 0:
            raise ValueError(f'Could not set image area (SDK return code {success}).')

    def get_exposure_time(self) -> int:
        cdef uint64_t pExposureTime, pDelay
        cdef bool immediately
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_GetExposure(self._handle, &pExposureTime, &pDelay, &immediately)
        if success < 0:
            raise ValueError('Could not fetch exposure time.')
        return pExposureTime

    def set_exposure_time(self, exptime_ns: int):
        cdef LIBFLIPRO_API success
        cdef bool immediately = False
        cdef uint64_t exptime_c = exptime_ns
        with nogil:
            success = FPROCtrl_SetExposure(self._handle, exptime_c, 0, immediately)
        if success < 0:
            raise ValueError(f'Could not set exposure time (SDK return code {success}).')

    def get_frame_size(self):
        # calculate size of the frame to retrieve from camera
        cdef LIBFLIPRO_API size
        with nogil:
            size = FPROFrame_ComputeFrameSize(self._handle)
        return size

    def start_exposure(self):
        # start exposure
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_CaptureStart(self._handle, 1)
        if success < 0:
            raise ValueError('Could not start exposure.')

    def read_exposure(self, frame_size):
        # allocate memory
        cdef uint32_t c_frame_size = frame_size
        cdef uint8_t *frame_data = <uint8_t *> malloc(c_frame_size * sizeof(uint8_t))

        # create buffers, only request merged image
        cdef FPROUNPACKEDIMAGES buffers
        buffers.pMergedImage = NULL
        buffers.pMetaData = NULL
        buffers.pHighImage = NULL
        buffers.pLowImage = NULL
        buffers.bMergedImageRequest = True
        buffers.bMetaDataRequest = False
        buffers.bHighImageRequest = False
        buffers.bLowImageRequest = False

        # create stats, don't request anything
        cdef FPROUNPACKEDSTATS stats
        stats.bLowRequest = False
        stats.bHighRequest = False
        stats.bMergedRequest = False

        # get image size
        _, _, width, height = self.get_image_area()
        xbin, ybin = self.get_binning()
        width = width // xbin
        height = height // ybin

        # read frame
        # A window narrower than the sensor can be read once, then the KL4040 fails every read until the camera is
        # closed and opened again (LIBUSB_ERROR_OVERFLOW and PROTO, see specs/plans/2026-12-15-window-strips.md).
        # FliProKL4040Camera and the GUI therefore always read the full sensor.
        cdef LIBFLIPRO_API success
        cdef np.ndarray data
        with nogil:
            success = FPROFrame_GetVideoFrameUnpacked(self._handle, frame_data, &c_frame_size, 100, &buffers, &stats)
        if success < 0:
            free(frame_data)
            raise ValueError('Could not fetch frame.')

        # the buffers of the unpacked images belong to the SDK and are freed after copying, also on errors
        try:
            # check size
            if width * height * sizeof(uint16_t) != buffers.uiMergedBufferSize:
                raise ValueError('Invalid image size.')

            # create numpy array of given dimensions
            data = np.empty((height, width), dtype=np.ushort)

            # get pointer to data and copy data
            memcpy(<void*> data.data, buffers.pMergedImage, buffers.uiMergedBufferSize)
        finally:
            free(frame_data)
            with nogil:
                FPROFrame_FreeUnpackedBuffers(&buffers)
        return data

    def stop_exposure(self):
        # start exposure
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_CaptureStop(self._handle)
        if success < 0:
            raise ValueError('Could not stop exposure.')

    def is_available(self):
        cdef bool pAvailable
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_IsAvailable(self._handle, &pAvailable)
        if success < 0:
            raise ValueError('Could not fetch exposure status.')
        return pAvailable

    def get_sensor_temperature(self):
        cdef int32_t pTemp
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_GetSensorTemperature(self._handle, &pTemp)
        if success < 0:
            raise ValueError('Could not fetch sensor temperature.')
        return pTemp

    def get_temperatures(self):
        cdef double pAmbientTemp, pBaseTemp, pCoolerTemp
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_GetTemperatures(self._handle, &pAmbientTemp, &pBaseTemp, &pCoolerTemp)
        if success < 0:
            raise ValueError('Could not fetch temperatures.')
        return pAmbientTemp, pBaseTemp, pCoolerTemp

    def get_temperature_set_point(self):
        cdef double pSetPoint
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_GetTemperatureSetPoint(self._handle, &pSetPoint)
        if success < 0:
            raise ValueError('Could not get setpoint temperature.')
        return pSetPoint

    def set_temperature_set_point(self, temp):
        cdef double dblSetPoint = temp
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_SetTemperatureSetPoint(self._handle, dblSetPoint)
        if success < 0:
            raise ValueError('Could not fetch setpoint temperature.')

    def get_cooler_duty_cycle(self):
        cdef uint32_t pDutyCycle
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_GetCoolerDutyCycle(self._handle, &pDutyCycle)
        if success < 0:
            raise ValueError('Could not fetch cooler duty cycle.')
        return pDutyCycle

    def get_binning(self):
        cdef uint32_t pXBin, pYBin
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetBinning(self._handle, &pXBin, &pYBin)
        if success < 0:
            raise ValueError('Could not fetch binning.')
        return pXBin, pYBin

    def set_binning(self, x, y):
        cdef uint32_t x_c = x
        cdef uint32_t y_c = y
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_SetBinning(self._handle, x_c, y_c)
        if success < 0:
            raise ValueError(f'Could not set binning (SDK return code {success}).')

    # ---- sensor controls used by tools/characterize.py (additive, not used by FliProCamera) ----

    def get_device_version(self) -> dict:
        cdef FPRODEVICEVERS vers
        cdef LIBFLIPRO_API success
        memset(&vers, 0, sizeof(vers))
        with nogil:
            success = FPROCam_GetDeviceVersion(self._handle, &vers)
        if success < 0:
            raise ValueError('Could not fetch device version.')
        return {
            "firmware": PyUnicode_FromWideChar(<wchar_t*>vers.cFirmwareVersion, -1),
            "fpga": PyUnicode_FromWideChar(<wchar_t*>vers.cFPGAVersion, -1),
            "controller": PyUnicode_FromWideChar(<wchar_t*>vers.cControllerVersion, -1),
            "host_hardware": PyUnicode_FromWideChar(<wchar_t*>vers.cHostHardwareVersion, -1),
        }

    def get_mode_count(self) -> Tuple[int, int]:
        """Returns the number of sensor modes and the index of the current one."""
        cdef uint32_t count, current
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetModeCount(self._handle, &count, &current)
        if success < 0:
            raise ValueError('Could not fetch mode count.')
        return count, current

    def get_mode(self, index) -> str:
        cdef uint32_t index_c = index
        cdef FPROSENSMODE mode
        cdef LIBFLIPRO_API success
        memset(&mode, 0, sizeof(mode))
        with nogil:
            success = FPROSensor_GetMode(self._handle, index_c, &mode)
        if success < 0:
            raise ValueError('Could not fetch mode.')
        return PyUnicode_FromWideChar(<wchar_t*>mode.wcModeName, -1)

    def get_modes(self) -> List[Tuple[int, str]]:
        """Returns (index, name) of all sensor modes."""
        count, _ = self.get_mode_count()
        return [(i, self.get_mode(i)) for i in range(count)]

    def set_mode(self, index):
        cdef uint32_t index_c = index
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_SetMode(self._handle, index_c)
        if success < 0:
            raise ValueError(f'Could not set mode (SDK return code {success}).')

    def get_hdr_enable(self) -> bool:
        cdef bool enabled
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetHDREnable(self._handle, &enabled)
        if success < 0:
            raise ValueError('Could not fetch HDR state.')
        return enabled

    def get_gain_table(self, table) -> List[Tuple[float, int]]:
        """Gain table (0: low gain channel, 1: high gain channel) as (gain, device index); gain is the table value
        divided by FPRO_GAIN_SCALE_FACTOR (1000)."""
        cdef FPROGAINTABLE table_c = <FPROGAINTABLE>table
        cdef FPROGAINVALUE values[256]
        cdef uint32_t num = 256
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetGainTable(self._handle, table_c, values, &num)
        if success < 0:
            raise ValueError('Could not fetch gain table.')
        return [(values[i].uiValue / 1000.0, values[i].uiDeviceIndex) for i in range(num)]

    def get_gain_index(self, table) -> int:
        cdef FPROGAINTABLE table_c = <FPROGAINTABLE>table
        cdef uint32_t index
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetGainIndex(self._handle, table_c, &index)
        if success < 0:
            raise ValueError('Could not fetch gain index.')
        return index

    def set_gain_index(self, table, index):
        cdef FPROGAINTABLE table_c = <FPROGAINTABLE>table
        cdef uint32_t index_c = index
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_SetGainIndex(self._handle, table_c, index_c)
        if success < 0:
            raise ValueError(f'Could not set gain index (SDK return code {success}).')

    def get_black_level(self, channel) -> int:
        """Black level adjust of a channel (0: LDR, 1: HDR)."""
        cdef FPROBLACKADJUSTCHAN chan_c = <FPROBLACKADJUSTCHAN>channel
        cdef uint32_t value
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetBlackLevelAdjustEx(self._handle, chan_c, &value)
        if success < 0:
            raise ValueError('Could not fetch black level.')
        return value

    def set_black_level(self, channel, value):
        cdef FPROBLACKADJUSTCHAN chan_c = <FPROBLACKADJUSTCHAN>channel
        cdef uint32_t value_c = value
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_SetBlackLevelAdjustEx(self._handle, chan_c, value_c)
        if success < 0:
            raise ValueError(f'Could not set black level (SDK return code {success}).')

    def get_black_sun(self, channel) -> int:
        cdef FPROBLACKADJUSTCHAN chan_c = <FPROBLACKADJUSTCHAN>channel
        cdef uint32_t value
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetBlackSunAdjustEx(self._handle, chan_c, &value)
        if success < 0:
            raise ValueError('Could not fetch black sun.')
        return value

    def set_black_sun(self, channel, value):
        cdef FPROBLACKADJUSTCHAN chan_c = <FPROBLACKADJUSTCHAN>channel
        cdef uint32_t value_c = value
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_SetBlackSunAdjustEx(self._handle, chan_c, value_c)
        if success < 0:
            raise ValueError(f'Could not set black sun (SDK return code {success}).')

    def get_high_gain_only(self) -> bool:
        cdef bool enabled
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_GetHighGainOnlyEnable(self._handle, &enabled)
        if success < 0:
            raise ValueError('Could not fetch high gain only mode.')
        return enabled

    def set_high_gain_only(self, enable):
        cdef bool enable_c = enable
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROSensor_SetHighGainOnlyEnable(self._handle, enable_c)
        if success < 0:
            raise ValueError(f'Could not set high gain only mode (SDK return code {success}).')

    def get_dummy_pixel_enable(self) -> bool:
        cdef bool enabled
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_GetDummyPixelEnable(self._handle, &enabled)
        if success < 0:
            raise ValueError('Could not fetch dummy pixel state.')
        return enabled

    def set_dummy_pixel_enable(self, enable):
        cdef bool enable_c = enable
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_SetDummyPixelEnable(self._handle, enable_c)
        if success < 0:
            raise ValueError(f'Could not set dummy pixels (SDK return code {success}).')

    def get_reference_rows(self) -> Tuple[int, int]:
        """Returns the number of pre-frame and post-frame reference rows."""
        cdef uint32_t pre, post
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_GetReferenceRowPreFrameCount(self._handle, &pre)
        if success < 0:
            raise ValueError('Could not fetch pre-frame reference rows.')
        with nogil:
            success = FPROFrame_GetReferenceRowPostFrameCount(self._handle, &post)
        if success < 0:
            raise ValueError('Could not fetch post-frame reference rows.')
        return pre, post

    def set_reference_rows(self, pre, post):
        cdef uint32_t pre_c = pre
        cdef uint32_t post_c = post
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROFrame_SetReferenceRowPreFrameCount(self._handle, pre_c)
        if success < 0:
            raise ValueError(f'Could not set pre-frame reference rows (SDK return code {success}).')
        with nogil:
            success = FPROFrame_SetReferenceRowPostFrameCount(self._handle, post_c)
        if success < 0:
            raise ValueError(f'Could not set post-frame reference rows (SDK return code {success}).')

    def get_electrically_black_pixel_enable(self) -> bool:
        cdef bool enabled
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_GetElectricallyBlackPixelEnable(self._handle, &enabled)
        if success < 0:
            raise ValueError('Could not fetch electrically black pixel state.')
        return enabled

    def set_electrically_black_pixel_enable(self, enable):
        cdef bool enable_c = enable
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_SetElectricallyBlackPixelEnable(self._handle, enable_c)
        if success < 0:
            raise ValueError(f'Could not set electrically black pixels (SDK return code {success}).')

    def get_fan_enable(self) -> bool:
        cdef bool enabled
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_GetFanEnable(self._handle, &enabled)
        if success < 0:
            raise ValueError('Could not fetch fan state.')
        return enabled

    def set_fan_enable(self, enable):
        cdef bool enable_c = enable
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_SetFanEnable(self._handle, enable_c)
        if success < 0:
            raise ValueError(f'Could not set fan (SDK return code {success}).')

    def get_heater_power(self) -> int:
        cdef uint32_t power
        cdef LIBFLIPRO_API success
        with nogil:
            success = FPROCtrl_GetHeaterPower(self._handle, &power)
        if success < 0:
            raise ValueError('Could not fetch heater power.')
        return power

    def read_exposure_unpacked(self, frame_size) -> dict:
        """Reads a frame and returns the low gain, high gain and merged images as a dict of uint16 arrays (None if the
        camera did not deliver the image, e.g. low in a non-HDR mode). An image whose size does not match the image area
        is returned flat."""
        cdef uint32_t c_frame_size = frame_size
        cdef uint8_t *frame_data = <uint8_t *> malloc(c_frame_size * sizeof(uint8_t))
        if frame_data == NULL:
            raise MemoryError()

        cdef FPROUNPACKEDIMAGES buffers
        memset(&buffers, 0, sizeof(buffers))
        buffers.bMergedImageRequest = True
        buffers.bHighImageRequest = True
        buffers.bLowImageRequest = True

        cdef FPROUNPACKEDSTATS stats
        memset(&stats, 0, sizeof(stats))

        _, _, width, height = self.get_image_area()
        xbin, ybin = self.get_binning()
        width = width // xbin
        height = height // ybin

        cdef LIBFLIPRO_API success
        cdef np.ndarray data
        result = {}
        try:
            with nogil:
                success = FPROFrame_GetVideoFrameUnpacked(self._handle, frame_data, &c_frame_size, 100, &buffers, &stats)
            if success < 0:
                raise ValueError('Could not fetch frame.')

            for name, ptr, size in (
                ("low", <size_t>buffers.pLowImage, buffers.uiLowBufferSize),
                ("high", <size_t>buffers.pHighImage, buffers.uiHighBufferSize),
                ("merged", <size_t>buffers.pMergedImage, buffers.uiMergedBufferSize),
            ):
                if ptr == 0 or size == 0:
                    result[name] = None
                    continue
                n = size // sizeof(uint16_t)
                if width * height == n:
                    data = np.empty((height, width), dtype=np.ushort)
                else:
                    data = np.empty(n, dtype=np.ushort)
                memcpy(<void*> data.data, <void*><size_t>ptr, size)
                result[name] = data
        finally:
            free(frame_data)
            with nogil:
                FPROFrame_FreeUnpackedBuffers(&buffers)
        return result
