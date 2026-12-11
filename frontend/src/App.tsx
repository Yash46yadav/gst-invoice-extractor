import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import {
  ArrowDownRight,
  Check,
  ChevronDown,
  CircleAlert,
  FileText,
  Minus,
  Plus,
  ScanLine,
} from 'lucide-react'

type FieldKey = 'invoiceNo' | 'seller' | 'grandTotal' | 'cgst' | 'sgst' | 'igst'
type Draft = Record<FieldKey, string>
type Section = 'details' | 'taxes'

const fields = {
  invoiceNo: { label: 'Invoice number', section: 'details' },
  seller: { label: 'Supplier name', section: 'details' },
  grandTotal: { label: 'Grand total', section: 'details' },
  cgst: { label: 'CGST', section: 'taxes' },
  sgst: { label: 'SGST', section: 'taxes' },
  igst: { label: 'IGST', section: 'taxes' },
} satisfies Record<FieldKey, { label: string; section: Section }>

const fieldKeys = Object.keys(fields) as FieldKey[]
const moneyPattern = /^\d{1,16}(?:\.\d{1,2})?$/
const samples = [
  { id: 'TXT-204', method: 'PDF text layer' },
  { id: 'TEST-001', method: 'Image-only · Qwen' },
] as const

type SampleId = (typeof samples)[number]['id']

function initialDraft(invoiceNo: string): Draft {
  return { invoiceNo, seller: '', grandTotal: '100.00', cgst: '', sgst: '', igst: '' }
}

function App() {
  const [selected, setSelected] = useState<SampleId>('TXT-204')
  const [drafts, setDrafts] = useState<Record<SampleId, Draft>>({
    'TXT-204': initialDraft('TXT-204'),
    'TEST-001': initialDraft('TEST-001'),
  })
  const [section, setSection] = useState<Section>('details')
  const [showFindings, setShowFindings] = useState(false)
  const [focused, setFocused] = useState<FieldKey | null>(null)
  const [zoom, setZoom] = useState(100)

  const sample = samples.find(({ id }) => id === selected)!
  const saved = drafts[selected]

  function changeSample(id: SampleId) {
    setSelected(id)
    setSection('details')
    setShowFindings(false)
    setFocused(null)
    setZoom(100)
  }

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
        <label className="picker">
          <span className="sr-only">Select demo invoice</span>
          <select value={selected} onChange={(event) => changeSample(event.target.value as SampleId)}>
            {samples.map(({ id }) => <option key={id} value={id}>{id}</option>)}
          </select>
          <ChevronDown size={15} aria-hidden="true" />
        </label>
      </header>

      <div className="page-heading">
        <div>
          <p className="eyebrow">Invoice review</p>
          <h1>{selected}</h1>
        </div>
        <span className="status"><span aria-hidden="true" />Needs review</span>
      </div>

      <div className="review-layout">
        <section className="preview glass" aria-labelledby="preview-title">
          <header className="panel-heading">
            <div>
              <h2 id="preview-title">Invoice preview</h2>
              <p>Sample reconstruction · {sample.method}</p>
            </div>
            <div className="zoom" aria-label="Preview zoom">
              <button type="button" aria-label="Zoom out" disabled={zoom <= 80}
                onClick={() => setZoom((value) => value - 10)}><Minus size={15} /></button>
              <output aria-live="polite">{zoom}%</output>
              <button type="button" aria-label="Zoom in" disabled={zoom >= 150}
                onClick={() => setZoom((value) => value + 10)}><Plus size={15} /></button>
            </div>
          </header>

          <div className="document-canvas" role="region" aria-label="Scrollable invoice preview" tabIndex={0}>
            <div className="paper demo-paper" style={{ width: `${zoom}%`, fontSize: `${0.14 * zoom}px` }}>
              <FileText size={27} aria-hidden="true" />
              <p className="paper-title">Purchase invoice</p>
              <div className={`paper-row ${focused === 'invoiceNo' ? 'paper-focus' : ''}`}>
                <span>Invoice no.</span><strong>{selected}</strong>
              </div>
              <div className="paper-line">
                <span>Item</span><span>Qty</span><span>Unit price</span>
                <strong>Office supplies</strong><strong>2</strong><strong>50.00</strong>
              </div>
              <div className={`paper-row paper-total ${focused === 'grandTotal' ? 'paper-focus' : ''}`}>
                <span>Total</span><strong>INR 100.00</strong>
              </div>
            </div>
          </div>
          <footer className="preview-footer"><span>Page 1 of 1</span><span>Demo document</span></footer>
        </section>

        <ReviewForm key={selected} saved={saved} section={section}
          setSection={setSection} showFindings={showFindings} setShowFindings={setShowFindings}
          onFocus={setFocused} onSave={(draft) => setDrafts((prev) => ({ ...prev, [selected]: draft }))} />
      </div>
    </main>
  )
}

type ReviewFormProps = {
  saved: Draft
  section: Section
  setSection: (section: Section) => void
  showFindings: boolean
  setShowFindings: (visible: boolean) => void
  onFocus: (field: FieldKey | null) => void
  onSave: (draft: Draft) => void
}

function ReviewForm({
  saved, section, setSection, showFindings, setShowFindings, onFocus, onSave,
}: ReviewFormProps) {
  const [draft, setDraft] = useState(saved)
  const [feedback, setFeedback] = useState<'idle' | 'saved' | 'invalid'>('idle')
  const inputs = useRef<Partial<Record<FieldKey, HTMLInputElement | null>>>({})
  const form = useRef<HTMLFormElement>(null)
  const dirty = fieldKeys.some((key) => draft[key] !== saved[key])
  const invalid = fieldKeys.filter((key) => {
    const value = draft[key].trim()
    if (key === 'invoiceNo') return !value
    if (key === 'seller') return false
    return value ? !moneyPattern.test(value) : key === 'grandTotal'
  })
  const findings = fieldKeys.flatMap((key) => {
    if (invalid.includes(key)) {
      return [{ key, message: key === 'invoiceNo' ? 'Enter the invoice number.' : 'Enter a valid amount.' }]
    }
    if (key === 'seller' && !draft.seller.trim()) {
      return [{ key, message: 'Supplier name is missing.' }]
    }
    return []
  })

  function jumpTo(key: FieldKey) {
    setSection(fields[key].section)
    setShowFindings(false)
    requestAnimationFrame(() => {
      const input = inputs.current[key]
      if (input) input.focus()
      else form.current?.querySelector<HTMLInputElement>(`#field-${key}`)?.focus()
    })
  }

  function save(event: FormEvent) {
    event.preventDefault()
    if (invalid.length) {
      setFeedback('invalid')
      jumpTo(invalid[0])
      return
    }
    const cleaned = { ...draft }
    for (const key of fieldKeys) cleaned[key] = draft[key].trim()
    setDraft(cleaned)
    onSave(cleaned)
    setFeedback('saved')
  }

  return (
    <form ref={form} className="review glass" onSubmit={save} noValidate aria-labelledby="review-title">
      <header className="panel-heading">
        <div>
          <h2 id="review-title">Extracted fields</h2>
          <p>Check each value against the invoice.</p>
        </div>
        <button type="button" className="findings-toggle" aria-expanded={showFindings}
          aria-controls="invoice-findings" onClick={() => setShowFindings(!showFindings)}>
          <CircleAlert size={16} aria-hidden="true" />
          <span>Findings</span><span className="count" key={findings.length}>{findings.length}</span>
        </button>
      </header>

      <div className="review-scroll" role="region" aria-label="Extracted invoice data" tabIndex={0}>
      {showFindings && (
        <div className="findings" id="invoice-findings">
          {findings.length ? findings.map(({ key, message }) => (
            <button type="button" key={key} onClick={() => jumpTo(key)}>
              <span><strong>{fields[key].label}</strong><small>{message}</small></span>
              <ArrowDownRight size={17} aria-hidden="true" />
            </button>
          )) : <p>No findings in this draft.</p>}
        </div>
      )}

      <div className="section-switch" role="group" aria-label="Field sections">
        <button type="button" aria-pressed={section === 'details'}
          onClick={() => setSection('details')}>Invoice details</button>
        <button type="button" aria-pressed={section === 'taxes'}
          onClick={() => setSection('taxes')}>Tax breakdown</button>
      </div>

      <div className="form-fields" key={section}>
        {fieldKeys.filter((key) => fields[key].section === section).map((key) => {
          const money = key !== 'invoiceNo' && key !== 'seller'
          const issue = findings.find((finding) => finding.key === key)
          return (
            <div className="field" key={key}>
              <label htmlFor={`field-${key}`}>{fields[key].label}</label>
              <div className={`input-shell ${money ? 'amount' : ''}`}>
                {money && <span aria-hidden="true">₹</span>}
                <input
                  id={`field-${key}`}
                  ref={(node) => { inputs.current[key] = node }}
                  className={key === 'seller' ? '' : 'mono'}
                  value={draft[key]}
                  inputMode={money ? 'decimal' : 'text'}
                  placeholder={money && section === 'taxes' ? 'Blank' : undefined}
                  aria-invalid={invalid.includes(key)}
                  aria-describedby={issue ? `hint-${key}` : undefined}
                  onFocus={() => onFocus(key)}
                  onBlur={() => onFocus(null)}
                  onChange={(event) => {
                    const value = event.target.value
                    setDraft((previous) => ({ ...previous, [key]: value }))
                    setFeedback('idle')
                  }}
                />
              </div>
              {issue && <small id={`hint-${key}`} className="field-hint">{issue.message}</small>}
            </div>
          )
        })}
        {section === 'taxes' && <p className="tax-note">A blank tax field means no amount was extracted.</p>}
      </div>

      </div>
      <footer className="review-footer">
        <p role="status">
          {feedback === 'invalid' ? 'Check the highlighted fields.'
            : feedback === 'saved' ? 'Saved for this session.'
            : dirty ? 'Unsaved corrections' : 'Draft ready for review'}
        </p>
        <button className={`save ${feedback === 'saved' ? 'save-success' : ''}`} disabled={!dirty}>
          {feedback === 'saved' && <Check size={16} aria-hidden="true" />}
          {feedback === 'saved' ? 'Saved' : 'Save corrections'}
        </button>
      </footer>
    </form>
  )
}

export default App
