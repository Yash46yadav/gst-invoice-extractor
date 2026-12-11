import { useRef, useState } from 'react'
import type { FormEvent } from 'react'

export type UploadBatch = { items: Array<{
  index: number
  outcome: 'accepted' | 'duplicate' | 'rejected'
  invoice_id?: string
  error?: { message: string }
}> }

export default function UploadPanel({ upload, onCompleted }: {
  upload: (body: FormData) => Promise<UploadBatch>
  onCompleted: () => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [results, setResults] = useState<string[]>([])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const files = Array.from(input.current?.files ?? [])
    setError('')
    setResults([])
    if (!files.length || files.length > 10) {
      setError('Choose between 1 and 10 files.')
      return
    }
    if (files.some((file) => file.size > 10_000_000)) {
      setError('Each file must be 10 MB or smaller.')
      return
    }
    setBusy(true)
    try {
      const body = new FormData()
      files.forEach((file) => body.append('files', file))
      const batch = await upload(body)
      setResults(batch.items.map((item) => {
        const name = files[item.index]?.name ?? `File ${item.index + 1}`
        return `${name}: ${item.outcome === 'accepted' ? 'Queued for extraction.'
          : item.outcome === 'duplicate' ? 'Already uploaded. Select the existing invoice below.'
          : item.error?.message ?? 'Upload rejected.'}`
      }))
      if (input.current) input.current.value = ''
      onCompleted()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Upload failed. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="upload-panel glass" onSubmit={submit} aria-label="Upload invoices" aria-busy={busy}>
      <div className="field">
        <label htmlFor="invoice-upload">Upload invoices</label>
        <input ref={input} id="invoice-upload" type="file" multiple
          accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
          disabled={busy} aria-describedby="upload-help" />
        <small id="upload-help" className="tax-note">PDF, PNG or JPEG · up to 10 MB each. Keep separate invoices in separate files.</small>
      </div>
      <button type="submit" className="save save-primary" disabled={busy}>{busy ? 'Uploading…' : 'Upload'}</button>
      {error && <p role="alert" className="field-hint">{error}</p>}
      {!!results.length && <ul role="status">{results.map((message, index) => <li key={index}>{message}</li>)}</ul>}
    </form>
  )
}
