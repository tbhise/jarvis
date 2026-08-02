import { CatalogPage } from '../components/CatalogPage'

export function Applications() {
  return (
    <CatalogPage
      kind="applications"
      title="Applications"
      description="Programs Friday can open, and how they receive a folder."
      fields={[
        { key: 'exe', label: 'Executable', placeholder: 'code.cmd', required: true },
        { key: 'open_with', label: 'Open with', placeholder: 'arguments' },
        { key: 'process_name', label: 'Process name', placeholder: 'Code.exe' },
        { key: 'display', label: 'Display name', placeholder: 'VS Code' },
      ]}
    />
  )
}
