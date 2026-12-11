import type { ReactNode } from 'react'
import './review-workspace.css'

type ReviewField = {
  path: string
  label: string
  value: string | null
}

type Props = {
  section: 'details' | 'items' | 'totals'
  fields: ReviewField[]
  renderField: (field: ReviewField) => ReactNode
}

const detailGroups = [
  { title: 'Invoice metadata', includes: (path: string) => /^\/(invoice_no|invoice_date|currency)$/.test(path) },
  { title: 'Vendor details', includes: (path: string) => path.startsWith('/seller/') },
  { title: 'Buyer details', includes: (path: string) => path.startsWith('/buyer/') },
  { title: 'Supply details', includes: (path: string) => /^\/(place_of_supply_state_code|supply_context)$/.test(path) },
]

const columnNames: Record<string, string> = {
  description: 'Description',
  hsn_sac: 'HSN / SAC',
  quantity: 'Quantity',
  unit: 'Unit',
  unit_price: 'Unit price',
  discount_amount: 'Discount',
  taxable_value: 'Taxable value',
  cess_amount: 'Cess',
}

const taxNames: Record<string, string> = {
  cgst: 'CGST',
  sgst: 'SGST',
  igst: 'IGST',
  utgst: 'UTGST',
}

function columnLabel(key: string) {
  if (columnNames[key]) return columnNames[key]
  const [tax, field] = key.split('/')
  if (taxNames[tax] && field === 'rate_pct') return `${taxNames[tax]} rate (%)`
  if (taxNames[tax] && field === 'amount') return `${taxNames[tax]} amount`
  return key.replace(/[_/]+/g, ' ').replace(/^./, (letter) => letter.toUpperCase())
}

function LineItems({ fields, renderField }: Omit<Props, 'section'>) {
  const rows = new Map<number, Map<string, ReviewField>>()
  const columns = new Set<string>()

  for (const field of fields) {
    const match = /^\/items\/(\d+)\/(.+)$/.exec(field.path)
    if (!match) continue

    const index = Number(match[1])
    const column = match[2]
    const row = rows.get(index) ?? new Map<string, ReviewField>()
    row.set(column, field)
    rows.set(index, row)
    columns.add(column)
  }

  const keys = [...columns]
  const orderedKeys = [
    ...Object.keys(columnNames).filter((key) => columns.has(key)),
    ...keys.filter((key) => !Object.hasOwn(columnNames, key)),
  ]

  if (!rows.size) {
    return <p className="tax-note">No extracted fields in this section.</p>
  }

  return (
    <div className="review-table-scroll" role="region" aria-label="Editable line items" tabIndex={0}>
      <table className="review-items-table">
        <caption className="sr-only">Extracted invoice line items</caption>
        <thead>
          <tr>
            <th scope="col">Line</th>
            {orderedKeys.map((key) => <th key={key} scope="col">{columnLabel(key)}</th>)}
          </tr>
        </thead>
        <tbody>
          {[...rows].sort(([left], [right]) => left - right).map(([index, row]) => (
            <tr key={index}>
              <th scope="row">{index + 1}</th>
              {orderedKeys.map((key) => {
                const field = row.get(key)
                return <td key={key}>{field ? renderField(field) : '—'}</td>
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function ReviewFields({ section, fields, renderField }: Props) {
  if (!fields.length) {
    return <p className="tax-note review-section-empty">No extracted fields in this section.</p>
  }

  if (section === 'items') {
    return (
      <div className="review-field-groups">
        <LineItems fields={fields} renderField={renderField} />
      </div>
    )
  }

  const groups = section === 'totals'
    ? [{ title: 'Totals', fields }]
    : [
        ...detailGroups.map(({ title, includes }) => ({
          title,
          fields: fields.filter(({ path }) => includes(path)),
        })),
        {
          title: 'Other details',
          fields: fields.filter(({ path }) => !detailGroups.some(({ includes }) => includes(path))),
        },
      ]

  return (
    <div className="review-field-groups">
      {groups.filter((group) => group.fields.length).map((group) => (
        <fieldset key={group.title} className="review-field-group">
          <legend>{group.title}</legend>
          <div className="review-field-grid">
            {group.fields.map((field) => (
              <div key={field.path} className="review-field-cell">
                {renderField(field)}
              </div>
            ))}
          </div>
        </fieldset>
      ))}
    </div>
  )
}
