import { getLang } from '../i18n'

/** Une cellule : guillemets doublés, et pas de formule (un nom de fichier « =… » serait exécuté par Excel). */
function cell(value: string) {
  const safe = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value
  return `"${safe.replace(/"/g, '""')}"`
}

/** Fichier lisible par Excel : accents (BOM) et séparateur de la langue en cours. */
export function downloadCsv(name: string, rows: string[][]) {
  const separator = getLang() === 'en' ? ',' : ';'
  const text = rows.map((r) => r.map(cell).join(separator)).join('\r\n')
  const url = URL.createObjectURL(new Blob(['\ufeff', text], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
