from app.core.config import Settings, get_settings
from app.processing.conversion.base import BaseConverter, ConversionRequest, ConversionResult
from app.processing.conversion.document_converter import LibreOfficeDocumentConverter
from app.processing.conversion.image_converter import PillowImageConverter
from app.processing.conversion.video_converter import FFmpegVideoConverter


class ConverterRegistry:
    """Routes format conversions to the dedicated converter for each media/document category."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._converters: list[BaseConverter] = [
            PillowImageConverter(self.settings),
            FFmpegVideoConverter(self.settings),
            LibreOfficeDocumentConverter(self.settings),
        ]

    def get_converter(
        self, source_format: str, target_format: str
    ) -> BaseConverter | None:
        src = source_format.lower()
        dst = target_format.lower()
        for converter in self._converters:
            if converter.can_convert(src, dst):
                return converter
        return None

    def can_convert(self, source_format: str, target_format: str) -> bool:
        return self.get_converter(source_format, target_format) is not None

    def convert(self, request: ConversionRequest) -> ConversionResult:
        converter = self.get_converter(request.source_format, request.target_format)
        if converter is None:
            return ConversionResult(
                success=False,
                converter_name="none",
                source_format=request.source_format,
                target_format=request.target_format,
                error_message=(
                    f"No safe converter registered for '{request.source_format}' -> '{request.target_format}'."
                ),
            )
        return converter.convert(request)

    def supported_mappings(self) -> dict[str, list[str]]:
        mappings: dict[str, set[str]] = {}
        for converter in self._converters:
            for src, dst in converter.supported_pairs():
                mappings.setdefault(src, set()).add(dst)
        return {k: sorted(v) for k, v in sorted(mappings.items())}
