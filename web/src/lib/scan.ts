type Reader = (video: HTMLVideoElement) => Promise<string | null>
type Detector = { detect(image: HTMLVideoElement): Promise<{ rawValue: string }[]> }
declare global {
  interface Window {
    BarcodeDetector?: {
      new (options: { formats: string[] }): Detector
      getSupportedFormats(): Promise<string[]>
    }
  }
}

/** Reads the QR code in front of the camera: with the phone's own reader where there is one
 * (Android), otherwise in JavaScript (iPhone). */
export async function qrReader(): Promise<Reader> {
  const Native = window.BarcodeDetector
  if (Native && (await Native.getSupportedFormats()).includes('qr_code')) {
    const detector = new Native({ formats: ['qr_code'] })
    return async (video) => (await detector.detect(video))[0]?.rawValue ?? null
  }
  const { default: jsQR } = await import('jsqr')
  const canvas = document.createElement('canvas')
  const context = canvas.getContext('2d', { willReadFrequently: true })!
  return async (video) => {
    const scale = Math.min(1, 640 / video.videoWidth) // enough for a ticket, fast on old phones
    canvas.width = Math.round(video.videoWidth * scale)
    canvas.height = Math.round(video.videoHeight * scale)
    context.drawImage(video, 0, 0, canvas.width, canvas.height)
    const { data, width, height } = context.getImageData(0, 0, canvas.width, canvas.height)
    return jsQR(data, width, height, { inversionAttempts: 'dontInvert' })?.data || null
  }
}

const OUT_OF_SIGHT = 3000

/**
 * Whether a code the camera sees should be sent. A ticket held in front of the camera is read many
 * times a second and must count once, or its own second reading says "already used". The same code
 * counts again only after it was gone for a while: then someone else may be showing a copy.
 */
export function once() {
  let last = { code: '', at: 0 }
  return (code: string, now: number, busy: boolean): boolean => {
    if (code === last.code && now - last.at < OUT_OF_SIGHT) {
      last.at = now
      return false
    }
    if (busy) return false
    last = { code, at: now }
    return true
  }
}
