import { CatalogPage } from '../components/CatalogPage'

export function Websites() {
  return (
    <CatalogPage
      kind="websites"
      title="Websites"
      description="Sites reachable by name, with optional search support."
      fields={[
        { key: 'url', label: 'URL', placeholder: 'https://youtube.com', required: true },
        {
          key: 'search_url',
          label: 'Search URL template',
          placeholder: 'https://.../search?q={query}',
        },
        { key: 'display', label: 'Display name', placeholder: 'YouTube' },
      ]}
    />
  )
}
