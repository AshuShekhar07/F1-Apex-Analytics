/**
 * Share cards: a page element turned into a PNG, sent to the phone's share sheet (WhatsApp,
 * Instagram, ...) where the browser can share files, else downloaded. The image is made in the
 * browser; nothing is uploaded.
 */

import { toBlob } from 'html-to-image'

export type ShareOutcome = 'shared' | 'downloaded' | 'cancelled'

async function cardImage(node: HTMLElement): Promise<Blob> {
  // twice the size on screen, so it stays sharp in a story or a chat
  const blob = await toBlob(node, { pixelRatio: 2, cacheBust: true, backgroundColor: '#08080a' })
  if (!blob) throw new Error('Could not make the image')
  return blob
}

export async function shareCard(node: HTMLElement, fileName: string, text: string): Promise<ShareOutcome> {
  const blob = await cardImage(node)
  const file = new File([blob], `${fileName}.png`, { type: 'image/png' })
  const nav = navigator as Navigator & { canShare?: (data: ShareData) => boolean }
  if (nav.share && nav.canShare?.({ files: [file] })) {
    try {
      await nav.share({ files: [file], text })
      return 'shared'
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return 'cancelled'
      // a share sheet that failed: fall through to a download
    }
  }
  downloadBlob(blob, `${fileName}.png`)
  return 'downloaded'
}

export async function downloadCard(node: HTMLElement, fileName: string): Promise<void> {
  downloadBlob(await cardImage(node), `${fileName}.png`)
}

function downloadBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

/** Share a link (an invite) with the share sheet, else copy it. */
export async function shareLink(url: string, text: string): Promise<'shared' | 'copied' | 'cancelled'> {
  if (navigator.share) {
    try {
      await navigator.share({ url, text })
      return 'shared'
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return 'cancelled'
    }
  }
  await navigator.clipboard.writeText(`${text} ${url}`)
  return 'copied'
}
