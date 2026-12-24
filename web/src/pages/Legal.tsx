import { Notice } from '../components/ui'

// The text comes from a lawyer (backend roadmap 7.2). When it changes, change
// VITE_TERMS_VERSION here and TERMS_VERSION on the backend together, and keep the old text.
const Pending = ({ title }: { title: string }) => (
  <div className="page max-w-3xl pt-14">
    <title>{`${title} | EventHub`}</title>
    <h1 className="mb-6 text-3xl font-bold">{title}</h1>
    <Notice tone="warn">Nội dung đang được soạn. Trang web chưa mở bán chính thức.</Notice>
  </div>
)

export const Terms = () => <Pending title="Điều khoản sử dụng" />
export const Privacy = () => <Pending title="Chính sách dữ liệu" />
