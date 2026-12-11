import sys,json
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
sys.path.insert(0,str(Path('backend/tests').resolve()))
from test_gst_validation import invoice
from evaluation.synthetic import pdf,table_lines
doc=invoice.__wrapped__()
doc['invoice_no']['value']='MVP-BROWSER-001'
doc['items'][0]['description']['value']='Copy Paper'
doc['seller']['name']['value']='MVP Synthetic Supplier'
doc['buyer']['name']['value']='MVP Synthetic Buyer'
lines=['Invoice No: MVP-BROWSER-001','Invoice Date: 2026-04-01','Currency: INR','Seller: MVP Synthetic Supplier',f"Seller GSTIN: {doc['seller']['gstin']['value']}",'Seller State: 27','Buyer: MVP Synthetic Buyer',f"Buyer GSTIN: {doc['buyer']['gstin']['value']}",'Buyer State: 27','Place of Supply: 27','Supply Context: ordinary_domestic','Item: Copy Paper','Quantity: 2','Unit price: 50','HSN: 4802','Taxable value: 100','CGST rate: 9','CGST amount: 9','SGST rate: 9','SGST amount: 9','Discount: 0','Cess: 0','Total taxable value: 100','Total CGST: 9','Total SGST: 9','Total: INR 118']
lines += ['Unit: pack', 'IGST rate: 0', 'IGST amount: 0', 'UTGST rate: 0', 'UTGST amount: 0', 'Total IGST: 0', 'Total UTGST: 0', 'Total cess: 0', 'Other charges: 0', 'Round off: 0']
root=Path('local-data/mvp-browser');root.mkdir(exist_ok=True)
(root/'invoice.pdf').write_bytes(pdf([[(40,760-i*18,line) for i,line in enumerate(lines)]]))
(root/'expected.json').write_text(json.dumps(doc),encoding='utf8')
(root/'mixed.pdf').write_bytes(pdf([table_lines('SEPARATE-A'),table_lines('SEPARATE-B')]))
(root/'corrupt.pdf').write_bytes(b'%PDF-1.4\nsynthetic corrupt input')
print('Synthetic browser fixtures generated.')
