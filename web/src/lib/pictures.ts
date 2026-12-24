/**
 * A picture as the site needs it: a photo straight from a camera is 5 MB and 6,000 pixels wide, and
 * every customer would load all of it. JPEG, because Safari cannot write WebP, and because the
 * poster is also what Facebook and others show with a shared link.
 */
export async function shrink(file: File, longestSide: number): Promise<Blob> {
  if (file.size < 300_000) return file // a drawing in PNG is small, and sharper as it is
  try {
    const picture = await createImageBitmap(file)
    const scale = Math.min(1, longestSide / Math.max(picture.width, picture.height))
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(picture.width * scale)
    canvas.height = Math.round(picture.height * scale)
    const draw = canvas.getContext('2d')!
    draw.fillStyle = '#fff' // JPEG has no transparency: it would become black
    draw.fillRect(0, 0, canvas.width, canvas.height)
    draw.imageSmoothingQuality = 'high'
    draw.drawImage(picture, 0, 0, canvas.width, canvas.height)
    const small = await new Promise<Blob | null>((done) => canvas.toBlob(done, 'image/jpeg', 0.8))
    return small && small.size < file.size ? small : file
  } catch {
    return file // not a picture this browser can read: the server says what it accepts
  }
}
