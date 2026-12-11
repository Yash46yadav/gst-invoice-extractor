import ReviewFields from './ReviewFields'
import UploadPanel from './UploadPanel'
import type { UploadBatch } from './UploadPanel'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import {
  ArrowDownRight, ChevronLeft, ChevronRight, CircleAlert, Download,
  FileText, Minus, Plus, ScanLine,
} from 'lucide-react'

const API = '/api/v1'

type Workspace = { id: string; name: string; role: string }
type Session = { access_token: string; workspaces: Workspace[] }
type Invoice = { id: string; status: string; created_at: string }
type InvoicePage = { items: Invoice[]; next_cursor: string | null }
type Finding = { rule_id: string; path: string; severity: string; message: string }
type Page = { page_no: number; width: number; height: number }
type InvoiceDocument = Record<string, unknown>
type InvoiceDetail = {
  job_id: string
  status: string
  document: InvoiceDocument | null
  findings: Finding[]
  pages: Page[]
  review_reason: string | null
  base_revision: number
  approved_revision: number | null
}
type DraftResult = {
  revision: number
  document: InvoiceDocument
  findings: Finding[]
}
type ApprovalResult = {
  status: 'approved'
  revision: number
  findings: Finding[]
}
type Field = { path: string; label: string; value: string | null }
type Section = 'details' | 'items' | 'totals'
type ExportFormat = 'csv' | 'tally_xml'
type Action = 'save' | 'approve' | ExportFormat
type PreviewState =
  | { status: 'loading' }
  | { status: 'ready'; url: string }
  | { status: 'error'; message: string }

const exportsByFormat = {
  csv: { label: 'CSV', extension: 'csv', mediaType: 'text/csv' },
  tally_xml: { label: 'Tally XML', extension: 'xml', mediaType: 'application/xml' },
} as const

async function apiFetch(path: string, options: RequestInit = {}, token?: string) {
  const headers = new Headers(options.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)

  const response = await fetch(`${API}${path}`, { ...options, headers })
  if (response.status === 401 && token) {
    throw new Error('Your session expired. Sign out and sign in again.')
  }
  if (!response.ok) {
    const error = (await response.json().catch(() => null)) as {
      message?: string
      details?: { field?: string }
    } | null
    const message = error?.message || `Request failed (${response.status}).`
    const field = error?.details?.field
    throw new Error(typeof field === 'string' ? `${message} Check ${statusLabel(field)}.` : message)
  }
  return response
}

async function request<T>(
  path: string, options: RequestInit = {}, token?: string,
): Promise<T> {
  const response = await apiFetch(path, options, token)
  return (await response.json()) as T
}

function jsonRequest(method: 'POST' | 'PUT', body: object): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong.'
}

function statusLabel(status: string): string {
  return status.toLowerCase().replaceAll('_', ' ').replace(/^./, (c) => c.toUpperCase())
}

function labelFor(path: string): string {
  const names: Record<string, string> = {
    invoice_no: 'Invoice number',
    invoice_date: 'Invoice date',
    hsn_sac: 'HSN / SAC',
    cgst: 'CGST',
    sgst: 'SGST',
    utgst: 'UTGST',
    igst: 'IGST',
    gstin: 'GSTIN',
  }

  return path.split('/').filter(Boolean).map((part) => {
    if (/^\d+$/.test(part)) return `Line ${Number(part) + 1}`
    return names[part] ?? statusLabel(part)
  }).join(' · ')
}

function collectFields(node: unknown, path = ''): Field[] {
  if (Array.isArray(node)) {
    return node.flatMap((row, index) => collectFields(row, `${path}/${index}`))
  }
  if (!node || typeof node !== 'object') return []

  const record = node as Record<string, unknown>
  if (Object.hasOwn(record, 'value') && Object.hasOwn(record, 'confidence')) {
    return [{
      path,
      label: labelFor(path),
      value: typeof record.value === 'string' ? record.value : null,
    }]
  }

  return Object.entries(record).flatMap(([key, value]) => {
    if (key === 'schema_version' || key === 'row_id') return []
    return collectFields(value, `${path}/${key}`)
  })
}

function sectionFor(path: string): Section {
  if (path.startsWith('/items/')) return 'items'
  if (path.startsWith('/totals/')) return 'totals'
  return 'details'
}

function updateField(source: InvoiceDocument, path: string, value: string): InvoiceDocument {
  const document = structuredClone(source)
  let node: unknown = document

  for (const part of path.split('/').filter(Boolean)) {
    if (Array.isArray(node)) {
      node = node[Number(part)]
    } else if (node && typeof node === 'object') {
      node = (node as InvoiceDocument)[part]
    } else {
      return source
    }
  }

  if (!node || typeof node !== 'object') return source
  const field = node as InvoiceDocument
  field.value = value === '' ? null : value
  field.confidence = null
  return document
}

async function downloadInvoice(
  invoicePath: string, token: string, revision: number, format: ExportFormat,
) {
  const { label, extension, mediaType } = exportsByFormat[format]
  const query = new URLSearchParams({ format, revision: String(revision) })
  const response = await apiFetch(`${invoicePath}/export?${query}`, {}, token)
  const contentType = response.headers.get('content-type')?.split(';')[0]
  if (contentType !== mediaType) {
    throw new Error(`The export endpoint did not return ${label}.`)
  }

  const filename = response.headers.get('content-disposition')
    ?.match(/filename="(invoice-[a-f0-9-]+-r\d+\.(?:csv|xml))"/i)?.[1]
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename?.endsWith(`.${extension}`)
    ? filename
    : `invoice-r${revision}.${extension}`

  document.body.appendChild(anchor)
  try {
    anchor.click()
  } finally {
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 30_000)
  }
}

function Shell({ children, onSignOut }: { children: ReactNode; onSignOut?: () => void }) {
  return (
    <main className="workspace">
      <header className="topbar glass">
        <div className="brand">
          <span className="brand-icon"><ScanLine size={21} aria-hidden="true" /></span>
          <div>
            <span className="brand-name">GST Invoice Extractor</span>
            <span className="brand-context">Review workspace</span>
          </div>
        </div>
        {onSignOut && (
          <button type="button" className="findings-toggle" onClick={onSignOut}>
            Sign out
          </button>
        )}
      </header>
      {children}
    </main>
  )
}

function SignIn({ onSignIn }: { onSignIn: (session: Session) => void }) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    setPending(true)
    setError('')
    try {
      const session = await request<Session>('/auth/login', jsonRequest('POST', {
        email: fields.get('email'),
        password: fields.get('password'),
      }))
      onSignIn(session)
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="signin-screen">
      <header className="signin-intro">
        <div className="brand">
          <span className="brand-icon"><ScanLine size={21} aria-hidden="true" /></span>
          <div>
            <span className="brand-name">GST Invoice Extractor</span>
            <span className="brand-context">Review workspace</span>
          </div>
        </div>
        <div className="page-heading"><h1>Sign in</h1></div>
      </header>
      <div className="signin-panel">
      <form className="review glass" onSubmit={signIn}>
        <div className="form-fields">
          <div className="field">
            <label htmlFor="email">Email</label>
            <div className="input-shell">
              <input id="email" name="email" type="email" autoComplete="username" required />
            </div>
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <div className="input-shell">
              <input id="password" name="password" type="password" autoComplete="current-password" required />
            </div>
          </div>
          {error && <p className="field-hint" role="alert">{error}</p>}
        </div>
        <footer className="review-footer">
          <button type="submit" className="save" disabled={pending}>
            {pending ? 'Signing in…' : 'Sign in'}
          </button>
        </footer>
      </form>
      </div>
    </main>
  )
}

function PageImage({ path, token, page, zoom }: {
  path: string; token: string; page: Page; zoom: number
}) {
  const [state, setState] = useState<PreviewState>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let objectUrl: string | undefined

    async function load() {
      try {
        const response = await apiFetch(path, { signal: controller.signal }, token)
        if (response.headers.get('content-type')?.split(';')[0] !== 'image/png') {
          throw new Error('The preview endpoint did not return a PNG.')
        }
        const blob = await response.blob()
        if (controller.signal.aborted) return
        objectUrl = URL.createObjectURL(blob)
        setState({ status: 'ready', url: objectUrl })
      } catch (error) {
        if (!controller.signal.aborted) {
          setState({ status: 'error', message: errorMessage(error) })
        }
      }
    }

    void load()
    return () => {
      controller.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [path, token, attempt])

  if (state.status === 'loading') {
    return <p className="tax-note" role="status">Loading page {page.page_no}…</p>
  }

  if (state.status === 'error') {
    return (
      <div className="field">
        <p className="field-hint" role="alert">{state.message}</p>
        <button type="button" className="findings-toggle" onClick={() => {
          setState({ status: 'loading' })
          setAttempt((previous) => previous + 1)
        }}>
          Retry preview
        </button>
      </div>
    )
  }

  return (
    <img
      src={state.url}
      alt={`Invoice page ${page.page_no}`}
      className="invoice-page-image"
      style={{ width: `${zoom}%` }}
      onError={() => setState({ status: 'error', message: 'The preview image could not be displayed.' })}
    />
  )
}

function InvoicePreview({ pages, invoicePath, token }: {
  pages: Page[]; invoicePath: string; token: string
}) {
  const [pageIndex, setPageIndex] = useState(0)
  const [zoom, setZoom] = useState(100)
  const orderedPages = [...pages].sort((a, b) => a.page_no - b.page_no)
  const page = orderedPages[pageIndex]

  return (
    <section className="preview glass" aria-labelledby="preview-heading">
      <header className="panel-heading">
        <div>
          <h2 id="preview-heading">Invoice preview</h2>
          {page && <p>Page {pageIndex + 1} of {pages.length}</p>}
        </div>
        {page && (
          <div className="zoom" role="group" aria-label="Preview zoom">
            <button type="button" aria-label="Zoom out" disabled={zoom <= 80}
              onClick={() => setZoom((value) => value - 10)}><Minus size={15} /></button>
            <output aria-live="polite">{zoom}%</output>
            <button type="button" aria-label="Zoom in" disabled={zoom >= 150}
              onClick={() => setZoom((value) => value + 10)}><Plus size={15} /></button>
          </div>
        )}
      </header>

      <div className="document-canvas" role="region" aria-label="Scrollable invoice preview" tabIndex={0}>
        {page ? (
          <PageImage
            key={page.page_no}
            path={`${invoicePath}/pages/${page.page_no}/preview`}
            token={token}
            page={page}
            zoom={zoom}
          />
        ) : (
          <div className="paper">
            <FileText size={27} aria-hidden="true" />
            <p className="paper-title">No saved pages</p>
            <p>Page previews are available after extraction saves the invoice.</p>
          </div>
        )}
      </div>

      {pages.length > 1 && (
        <footer className="preview-footer">
          <button type="button" className="findings-toggle" disabled={pageIndex === 0}
            onClick={() => setPageIndex((index) => index - 1)}>
            <ChevronLeft size={16} aria-hidden="true" /> Previous
          </button>
          <button type="button" className="findings-toggle" disabled={pageIndex >= pages.length - 1}
            onClick={() => setPageIndex((index) => index + 1)}>
            Next <ChevronRight size={16} aria-hidden="true" />
          </button>
        </footer>
      )}
    </section>
  )
}

function InvoiceReview({ detail, invoicePath, token, onUpdate }: {
  detail: InvoiceDetail
  invoicePath: string
  token: string
  onUpdate: (next: InvoiceDetail) => void
}) {
  const [section, setSection] = useState<Section>('details')
  const [showFindings, setShowFindings] = useState(false)
  const [draft, setDraft] = useState(detail.document)
  const [busy, setBusy] = useState<Action | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const focusTarget = useRef<string | null>(null)

  const fields = collectFields(draft)
  const sectionFields = fields.filter(({ path }) => sectionFor(path) === section)
  const invoiceNo = fields.find(({ path }) => path === '/invoice_no')?.value
  const dirty = JSON.stringify(draft) !== JSON.stringify(detail.document)
  const canEdit = !!detail.document && ['needs_review', 'approved'].includes(detail.status)
  const showApprove = canEdit && (
    detail.status === 'needs_review' || detail.approved_revision == null
  )
  const canDownload = detail.status === 'approved' && !dirty &&
    detail.approved_revision != null && detail.approved_revision === detail.base_revision

  function focusField(path: string) {
    if (sectionFor(path) === section) {
      document.getElementById(`field-${path}`)?.focus()
    } else {
      focusTarget.current = path
      setSection(sectionFor(path))
    }
    setShowFindings(false)
  }

  useEffect(() => {
    const path = focusTarget.current
    if (path) {
      document.getElementById(`field-${path}`)?.focus()
      focusTarget.current = null
    }
  }, [section])

  async function runAction(action: Action, work: () => Promise<void>) {
    setBusy(action)
    setNotice('')
    setError('')
    try {
      await work()
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setBusy(null)
    }
  }

  function save() {
    if (!canEdit || !draft || !dirty || busy) return
    void runAction('save', async () => {
      const result = await request<DraftResult>(`${invoicePath}/draft`, jsonRequest('PUT', {
        document: draft,
        base_revision: detail.base_revision,
      }), token)
      setDraft(result.document)
      onUpdate({
        ...detail,
        status: 'needs_review',
        document: result.document,
        findings: result.findings,
        base_revision: result.revision,
        approved_revision: null,
      })
      setNotice('Corrections saved.')
    })
  }

  function approve() {
    if (!showApprove || dirty || busy) return
    const warningIds = [...new Set(detail.findings
      .filter(({ severity }) => severity === 'warning')
      .map(({ rule_id }) => rule_id))]
    const prompt = warningIds.length
      ? `Acknowledge ${warningIds.length} warning rule(s) and approve this revision?`
      : 'Approve this revision?'
    if (!window.confirm(prompt)) return

    void runAction('approve', async () => {
      const result = await request<ApprovalResult>(`${invoicePath}/approve`, jsonRequest('POST', {
        base_revision: detail.base_revision,
        warning_acknowledgments: warningIds,
      }), token)
      onUpdate({
        ...detail,
        status: result.status,
        findings: result.findings,
        base_revision: result.revision,
        approved_revision: result.revision,
      })
      setNotice('Revision approved.')
    })
  }

  function exportFile(format: ExportFormat) {
    const revision = detail.approved_revision
    if (!canDownload || revision == null || busy) return

    void runAction(format, async () => {
      await downloadInvoice(invoicePath, token, revision, format)
      setNotice(`${exportsByFormat[format].label} download started.`)
    })
  }

  return (
    <>
      <div className="page-heading">
        <h1>{invoiceNo ?? 'Invoice review'}</h1>
        <span className="status"><span aria-hidden="true" />{statusLabel(detail.status)}</span>
      </div>

      <div className="review-layout">
        <InvoicePreview pages={detail.pages} invoicePath={invoicePath} token={token} />

        <section className="review glass" aria-labelledby="fields-heading">
          <header className="panel-heading">
            <div>
              <h2 id="fields-heading">Extracted fields</h2>
              {detail.review_reason && <p>{statusLabel(detail.review_reason)}</p>}
            </div>
            <button type="button" className="findings-toggle" aria-expanded={showFindings}
              onClick={() => setShowFindings((open) => !open)}>
              <CircleAlert size={16} aria-hidden="true" />
              Findings <span className="count">{detail.findings.length}</span>
            </button>
          </header>

          <div className="review-scroll" role="region" aria-label="Extracted invoice data" tabIndex={0}>
          {showFindings && (
            <div className="findings">
              {!detail.findings.length && <p>No findings for this extraction.</p>}
              {detail.findings.map((finding, index) => {
                const field = fields.find(({ path }) => path === finding.path)
                  ?? fields.find(({ path }) => path.startsWith(`${finding.path}/`))
                const text = `${statusLabel(finding.severity)}: ${finding.message}`
                return field ? (
                  <button key={index} type="button" onClick={() => focusField(field.path)}>
                    <span><strong>{field.label}</strong><small>{text}</small></span>
                    <ArrowDownRight size={17} aria-hidden="true" />
                  </button>
                ) : <p key={index}>{text}</p>
              })}
            </div>
          )}

          <div className="section-switch" role="group" aria-label="Field sections">
            {(['details', 'items', 'totals'] as const).map((name) => (
              <button type="button" key={name} aria-pressed={section === name}
                onClick={() => setSection(name)}>
                {name === 'items' ? 'Line items' : statusLabel(name)}
              </button>
            ))}
          </div>

          <ReviewFields key={section} section={section} fields={sectionFields}
            renderField={(field) => {
              const issues = detail.findings.filter(({ path }) => path === field.path)
              const fieldId = `field-${field.path}`

              return (
                <div className="field" key={field.path}>
                  <label htmlFor={fieldId}>{field.label.split(' · ').at(-1)}</label>
                  <div className="input-shell">
                    <input
                      id={fieldId}
                      aria-label={field.label}
                      className="mono"
                      value={field.value ?? ''}
                      readOnly={!canEdit || busy !== null}
                      onChange={(event) => {
                        if (!draft) return
                        setDraft(updateField(draft, field.path, event.target.value))
                        setNotice('')
                        setError('')
                      }}
                      placeholder="Blank"
                      aria-invalid={issues.some(({ severity }) => severity === 'error')}
                      aria-describedby={issues.length ? `${fieldId}-hint` : undefined}
                    />
                  </div>
                  {!!issues.length && (
                    <small id={`${fieldId}-hint`} className="field-hint">
                      {issues.map(({ message }) => message).join(' ')}
                    </small>
                  )}
                </div>
              )
            }}
          />
          </div>

          {canEdit && (
            <footer className="review-footer">
              {error ? <p role="alert">{error}</p> : (
                <p role="status">{notice || (dirty ? 'Unsaved corrections' : `Revision ${detail.base_revision}`)}</p>
              )}
              <div className="review-actions">
                <button type="button" className={`save${dirty ? ' save-primary' : ''}`} disabled={!dirty || busy !== null} onClick={save}>
                  {busy === 'save' ? 'Saving…' : 'Save corrections'}
                </button>
                {showApprove && (
                  <button type="button" className="save save-primary" disabled={dirty || busy !== null} onClick={approve}>
                    {busy === 'approve' ? 'Approving…' : 'Approve'}
                  </button>
                )}
                {canDownload && (['csv', 'tally_xml'] as const).map((format) => {
                  const { label } = exportsByFormat[format]
                  return (
                    <button type="button" className="save" key={format}
                      disabled={busy !== null} onClick={() => exportFile(format)}>
                      <Download size={16} aria-hidden="true" />
                      {busy === format ? `Preparing ${label}…` : `Download ${label}`}
                    </button>
                  )
                })}
              </div>
            </footer>
          )}
        </section>
      </div>
    </>
  )
}

function JobProgress({ root, jobId, token, onRetry }: {
  root: string; jobId: string; token: string; onRetry: () => void
}) {
  const [job, setJob] = useState<{ status: string; stage: string; extraction_attempts: number;
    error: { code: string; message: string } | null } | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    async function poll() {
      try {
        const result = await request<NonNullable<typeof job>>(`${root}/jobs/${jobId}`, { signal: controller.signal }, token)
        if (!controller.signal.aborted) {
          setJob(result)
          if (['queued', 'processing'].includes(result.status)) timer = setTimeout(poll, 3000)
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError(errorMessage(failure))
      }
    }
    void poll()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [root, jobId, token])
  const retryable = job?.error && ['SCAN_UNAVAILABLE', 'MODEL_INVALID_OUTPUT', 'MODEL_TIMEOUT',
    'MODEL_OUT_OF_MEMORY', 'MODEL_UNAVAILABLE', 'RENDERER_UNAVAILABLE', 'STORAGE_UNAVAILABLE'].includes(job.error.code)
  return (
    <section className="job-progress glass" aria-label="Extraction progress">
      <h2>{job ? statusLabel(job.status) : 'Loading job…'}</h2>
      {error && <p role="alert">{error}</p>}
      {job?.error ? <p role="alert">{job.error.message}</p>
        : <p role="status">{job ? `${statusLabel(job.stage)}. This page updates automatically.` : 'Checking extraction status.'}</p>}
      {!!job?.extraction_attempts && <p>Extraction attempts: {job.extraction_attempts}</p>}
      {retryable && <button type="button" className="save" disabled={busy} onClick={async () => {
        setBusy(true); setError('')
        try { await request(`${root}/jobs/${jobId}/retry`, { method: 'POST' }, token); onRetry() }
        catch (failure) { setError(errorMessage(failure)) }
        finally { setBusy(false) }
      }}>{busy ? 'Retrying…' : 'Retry extraction'}</button>}
    </section>
  )
}

function InvoiceViewer({ workspaceId, token }: { workspaceId: string; token: string }) {
  const [refresh, setRefresh] = useState(0)
  const [page, setPage] = useState<InvoicePage | null>(null)
  const [cursor, setCursor] = useState<string | null>(null)
  const [invoiceId, setInvoiceId] = useState('')
  const [detail, setDetail] = useState<InvoiceDetail | null>(null)
  const [listError, setListError] = useState('')
  const [detailError, setDetailError] = useState('')
  const selectedId = useRef('')
  const root = `/workspaces/${encodeURIComponent(workspaceId)}/invoices`
  const invoicePath = `${root}/${encodeURIComponent(invoiceId)}`

  useEffect(() => {
    const controller = new AbortController()
    const query = new URLSearchParams({ limit: '30' })
    if (cursor) query.set('cursor', cursor)

    request<InvoicePage>(`${root}?${query}`, { signal: controller.signal }, token)
      .then((result) => {
        if (controller.signal.aborted) return
        const first = result.items.find((item) => item.id === selectedId.current)?.id ?? result.items[0]?.id ?? ''
        setPage(result)
        selectedId.current = first
        setInvoiceId(first)
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setListError(errorMessage(error))
      })

    return () => controller.abort()
  }, [root, token, cursor, refresh])

  useEffect(() => {
    if (!invoiceId) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined

    function poll() {
      request<InvoiceDetail>(invoicePath, { signal: controller.signal }, token)
      .then((result) => {
        if (!controller.signal.aborted && selectedId.current === invoiceId) {
          setDetail(result)
          setPage((previous) => previous && ({ ...previous, items: previous.items.map(
            (item) => item.id === invoiceId ? { ...item, status: result.status } : item,
          ) }))
          if (['queued', 'processing'].includes(result.status)) timer = setTimeout(poll, 3000)
        }
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && selectedId.current === invoiceId) {
          setDetailError(errorMessage(error))
        }
      })
    }
    poll()

    return () => { controller.abort(); clearTimeout(timer) }
  }, [invoiceId, invoicePath, token, refresh])

  function selectInvoice(id: string) {
    if (id === selectedId.current) return
    selectedId.current = id
    setDetail(null)
    setDetailError('')
    setInvoiceId(id)
  }

  function changePage(next: string | null) {
    setPage(null)
    setListError('')
    selectInvoice('')
    setCursor(next)
  }

  function updateInvoice(next: InvoiceDetail) {
    if (selectedId.current === invoiceId) setDetail(next)
    setPage((previous) => previous && ({
      ...previous,
      items: previous.items.map((item) => item.id === invoiceId
        ? { ...item, status: next.status }
        : item),
    }))
  }

  return (
    <>
      <UploadPanel upload={(body) => request<UploadBatch>(root, { method: 'POST', body }, token)}
        onCompleted={() => { selectInvoice(''); setCursor(null); setRefresh((value) => value + 1) }} />
      {listError && <p role="alert" className="field-hint">{listError}</p>}
      {!page && !listError && <p role="status">Loading invoices…</p>}
      {page && (
        <div className="section-switch">
          <label className="picker">
            <span className="sr-only">Invoice</span>
            <select value={invoiceId} onChange={(event) => selectInvoice(event.target.value)}>
              {!page.items.length && <option value="">No invoices</option>}
              {page.items.map((invoice) => (
                <option key={invoice.id} value={invoice.id}>
                  {invoice.id.slice(0, 8)} · {statusLabel(invoice.status)}
                </option>
              ))}
            </select>
          </label>
          {cursor && <button type="button" onClick={() => changePage(null)}>Newest</button>}
          {page.next_cursor && (
            <button type="button" onClick={() => changePage(page.next_cursor)}>Older</button>
          )}
        </div>
      )}
      {page && !page.items.length && (
        <p role="status">No invoices to review in this workspace.</p>
      )}
      {detailError && <p role="alert" className="field-hint">{detailError}</p>}
      {invoiceId && !detail && !detailError && <p role="status">Loading invoice…</p>}
      {detail && !detail.document && (
        <JobProgress key={`${invoiceId}-${detail.status}`} root={`/workspaces/${encodeURIComponent(workspaceId)}`} jobId={detail.job_id}
          token={token} onRetry={() => setRefresh((value) => value + 1)} />
      )}
      {detail?.document && (
        <InvoiceReview
          key={invoiceId}
          detail={detail}
          invoicePath={invoicePath}
          token={token}
          onUpdate={updateInvoice}
        />
      )}
    </>
  )
}

export default function LiveReview() {
  const [session, setSession] = useState<Session | null>(null)
  const [workspaceId, setWorkspaceId] = useState('')

  if (!session) {
    return <SignIn onSignIn={(next) => {
      setWorkspaceId(next.workspaces[0]?.id ?? '')
      setSession(next)
    }} />
  }

  return (
    <Shell onSignOut={() => setSession(null)}>
      <div className="section-switch">
        <label className="picker">
          <span className="sr-only">Workspace</span>
          <select value={workspaceId} onChange={(event) => setWorkspaceId(event.target.value)}>
            {!session.workspaces.length && <option value="">No workspaces</option>}
            {session.workspaces.map((workspace) => (
              <option key={workspace.id} value={workspace.id}>{workspace.name}</option>
            ))}
          </select>
        </label>
      </div>
      {!workspaceId && <p role="status">No workspaces are available for this account.</p>}
      {workspaceId && (
        <InvoiceViewer key={workspaceId} workspaceId={workspaceId} token={session.access_token} />
      )}
    </Shell>
  )
}
