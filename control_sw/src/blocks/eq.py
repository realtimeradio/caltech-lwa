import struct
import numpy as np
from .block import Block

class Eq(Block):
    """
    Instantiate a control interface for an Equalization block.

    :param host: CasperFpga interface for host.
    :type host: casperfpga.CasperFpga

    :param name: Name of block in Simulink hierarchy.
    :type name: str

    :param logger: Logger instance to which log messages should be emitted.
    :type logger: logging.Logger

    :param n_streams: Number of independent streams which may be delayed
    :type n_streams: int

    :param n_coeffs: Number of coefficients per input stream. Coefficients
        are shared among neighbouring frequency channels.
    :type n_coeffs: int

    """
    _WIDTH = 16 #: Coefficient bit width
    _BP = 2     #: Coefficient binary point position
    _FORMAT = 'H'#'L' 
    DITHER_AMP_MAX = 2**8 - 1 #: Maximum value of the dither amplitude registers
    DEFAULT_DITHER_AMP = 4    #: Default dither amplitude. Equivalent to the fixed amplitude of v7.7 firmware
    def __init__(self, host, name, n_streams=64, n_coeffs=2**9, logger=None):
        super(Eq, self).__init__(host, name, logger)
        self.n_streams = n_streams
        self.n_coeffs = n_coeffs
        self.n_cores = self.n_streams // 16
        self._stream_size = struct.calcsize(self._FORMAT)*self.n_coeffs

    def set_dither_amp(self, core, amp):
        """
        Set the amplitude of the dithering signal which is added
        to data after scaling, but before requantizing.

        :param core: Which of the `self.n_streams // 16` cores to set.
        :type core: int

        :param amp: Amplitude, in the range 0 to 255. The firmware multiplies a
            Gaussian noise signal, with an RMS of approximately 1, by ``amp / 256``.
            The dither RMS is thus approximately ``amp / 32`` LSBs of the 4-bit EQ
            output. An amplitude of 0 disables dithering.
        :type amp: int

        """
        assert core < self.n_cores
        assert amp == int(amp) and 0 <= amp <= self.DITHER_AMP_MAX, \
            "Dither amplitude must be an integer in the range 0 to %d" % self.DITHER_AMP_MAX
        self.write_int('core%d_dither_amp' % core, int(amp))

    def get_dither_amp(self, core):
        """
        Get the currently loaded dither amplitude.

        :param core: Which of the `self.n_streams // 16` cores to read.
        :type core: int

        :return: Dither amplitude. See ``set_dither_amp``.
        :rtype: int

        """
        assert core < self.n_cores
        return self.read_uint('core%d_dither_amp' % core)

    def set_dither_seed(self, core, seed):
        """
        Set the seed of the dither block, which is loaded on the next sync.

        :param core: Which of the `self.n_streams // 16` cores to load.
        :type core: int

        :param seed: Seed to load.
        :type seed: int

        """
        assert core < self.n_cores
        self.write_int('core%d_dither_seed' % core, seed)

    def get_dither_seed(self, core):
        """
        Get the seed of the dither block, which is loaded on the next sync.

        :param core: Which of the `self.n_streams // 16` cores to read.
        :type core: int

        :return: Seed register contents. This will only have been loaded if
            a sync was issued after it was set.
        :rtype: int

        """
        assert core < self.n_cores
        return self.read_uint('core%d_dither_seed' % core)

    def set_coeffs(self, stream, coeffs):
        """
        Set the coefficients for a data stream.
        Rounding and saturation will be applied before loading, so the provided
        coefficients may be integer or floating point.
        
        :param stream: ADC stream index to which coefficients should be applied.
        :type stream: int

        :param coeffs: Array of coefficients to load. This should be of length
            ``self.n_coeffs``, else an AssertionError will be raised.
        :type coeffs: list or numpy.ndarray

        """
        coeffs = np.array(coeffs)
        coeffs *= 2**self._BP
        if np.any(coeffs > (2**self._WIDTH - 1)):
            self._warning("Some coefficients out of range")
        # Make integer
        coeffs = np.array(coeffs, dtype=np.int64)
        # saturate coefficients
        coeffs[coeffs>(2**self._WIDTH - 1)] = 2**self._WIDTH - 1
        coeffs = list(coeffs)
        assert len(coeffs) == self.n_coeffs, "Length of provided coefficient vector should be %d" % self.n_coeffs
        coeffs_str = struct.pack('>%d%s' % (len(coeffs), self._FORMAT), *coeffs)
        coeff_reg = 'core%d_coeffs' % (stream // 16)
        stream_sub_index = stream % 16
        self.write(coeff_reg, coeffs_str, offset=self._stream_size * stream_sub_index)

    def plot_all_coefficients(self, db=False):
        """
        Plot EQ coefficients from all input paths.

        :param db: If True, plot 10log10(power). Else, plot linear.
        :type db: bool

        """
        from matplotlib import pyplot as plt
        for i in range(self.n_streams):
            coeffs = self.get_coeffs(i)
            if db:
                coeffs = 20*np.log10(coeffs)
            plt.plot(coeffs, label=i)
        plt.legend()
        plt.show()

    def get_coeffs(self, stream, return_as_int=False):
        """
        Get the coefficients currently loaded.
        Reads the actual coefficients from the board, returning these
        either as floats (which may, for example, be modified and then passed
        back to ``set_coeffs``) or as an integers with a scaling factor
        (which reflects precisely the values stored in the firmware registers).

        :param stream: ADC stream index to query.
        :type stream: int

        :param return_as_int: If True, return a tuple containing integer
            coefficients as stored on the FPGA, and a binary point scale.
            If False, return a floating point
            interpretation of the coefficients being applied to data.
        :type return_as_int: bool

        :return: If ``return_as_int``, return a tuple ``(coeffs, binary_point)``.
            ``coeffs`` is an array of ``self.n_coeffs`` coefficients currently
            being applied. ``binary_point`` is the position of the binary
            point with which these integers are scaled on the FPGA.
            If not ``return_as_int``, return ``coeffs``, an array of
            ``self.n_coeffs`` floating point coefficients.
            
        :rtype: (numpy.ndarray, int) or numpy.ndarray

        """
        coeff_reg = 'core%d_coeffs' % (stream // 16)
        stream_sub_index = stream % 16
        coeffs_str = self.read(coeff_reg, self._stream_size, offset= self._stream_size * stream_sub_index)
        coeffs = np.array(struct.unpack('>%d%s' % (self.n_coeffs, self._FORMAT), coeffs_str))
        if return_as_int:
            return coeffs, self._BP
        else:
            return np.array(coeffs, dtype=float) / (2**self._BP)

    def clip_count(self):
        """
        Get the total number of times any samples have clipped, since last sync.

        :return: Clip count.
        :rtype: int

        """
        clip_cnt = 0
        for i in range(self.n_streams // 16):
            clip_cnt += self.read_uint('core%d_clip_cnt' % i)
        return clip_cnt

    def get_status(self):
        """
        Get status and error flag dictionaries.

        Status keys:

            - clip_count: Number of clip events in the last sync period.
            - width: Bit width of coefficients
            - binary_point: Binary point position of coefficients
            - coefficients<``n``>: The currently loaded, integer-valued coefficients
              for ADC stream ``n``.
            - dither_amp: List of dither amplitudes, one per core. 0 means dithering is disabled.
            - dither_seed: List of seed register contents, one per core. A newly written
              seed is not used by the firmware until the next sync.

        :return: (status_dict, flags_dict) tuple. `status_dict` is a dictionary of
            status key-value pairs. flags_dict is
            a dictionary with all, or a sub-set, of the keys in `status_dict`. The values
            held in this dictionary are as defined in `error_levels.py` and indicate
            that values in the status dictionary are outside normal ranges.

        """
        stats = {}
        flags = {}
        stats['clip_count'] = self.clip_count()
        for stream in range(self.n_streams):
            coeffs, bp = self.get_coeffs(stream, return_as_int=True)
            stats['coefficients%.2d' % stream] = coeffs.tolist()
            assert bp == self._BP, "Software hardcoded for all coefficient BPs the same"
        stats['binary_point'] = self._BP
        stats['width'] = self._WIDTH
        stats['dither_amp'] = [self.get_dither_amp(core) for core in range(self.n_cores)]
        stats['dither_seed'] = [self.get_dither_seed(core) for core in range(self.n_cores)]
        return stats, flags

    def initialize(self, read_only=False):
        """
        Initialize block.

        :param read_only: If False, set all coefficients to some nominally sane value.
            Currently, this is 100.0. If True, do nothing.
        :type read_only: bool

        """
        COEFF = 300.
        if read_only:
            return
        for stream in range(self.n_streams):
            self.set_coeffs(stream, COEFF*np.ones(self.n_coeffs,dtype='>%s'%self._FORMAT))
