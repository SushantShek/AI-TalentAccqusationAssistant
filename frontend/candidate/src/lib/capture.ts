/**
 * Grab a JPEG from a playing <video> element. Returns base64 without the data-URL prefix,
 * ready for an `id_frame` message, or null when the element has no frame yet.
 */
export function captureJpegBase64(
  video: HTMLVideoElement | null,
  options: { maxWidth?: number; quality?: number } = {},
): string | null {
  if (!video || video.readyState < 2 || video.videoWidth === 0) return null;
  const maxWidth = options.maxWidth ?? 1280;
  const scale = Math.min(1, maxWidth / video.videoWidth);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  const context = canvas.getContext("2d");
  if (!context) return null;
  try {
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL("image/jpeg", options.quality ?? 0.85);
    const comma = dataUrl.indexOf(",");
    return comma >= 0 ? dataUrl.slice(comma + 1) : null;
  } catch {
    return null;
  }
}
