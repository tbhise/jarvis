import { CatalogPage } from '../components/CatalogPage'

export function Projects() {
  return (
    <CatalogPage
      kind="projects"
      title="Projects"
      description="Development projects and how to bring each one up."
      fields={[
        { key: 'path', label: 'Path', placeholder: 'E:\\repo\\sys' },
        { key: 'default_app', label: 'Default app', placeholder: 'vscode' },
        { key: 'start', label: 'Start command', placeholder: 'npm run dev' },
        { key: 'port', label: 'Port', placeholder: '5173' },
        { key: 'browser', label: 'Browser URL', placeholder: 'http://localhost:5173' },
        { key: 'test_command', label: 'Test command', placeholder: 'npm test' },
        { key: 'display', label: 'Display name' },
      ]}
    />
  )
}
