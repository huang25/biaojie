import { useEffect, useState } from "react";
import { Alert, App as AntApp, Avatar, Button, Form, Input, Modal, Select, Switch, Table, Tag } from "antd";
import { Plus, Trash2, Pencil, UserPlus } from "lucide-react";
import type { Category, Member, Project, User } from "./types";
import { api, errorText, post } from "./api";
import { IconButton, palette } from "./ui";
import { ProjectStorageSettings } from "./Storage";

export function ProjectSettings({ project, categories, canManage, onRefresh }: {
  project: Project; categories: Category[]; canManage: boolean; onRefresh: () => void;
}) {
  const { message, modal } = AntApp.useApp();
  const [members, setMembers] = useState<Member[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [editing, setEditing] = useState<Category | "new" | null>(null);
  const [busy, setBusy] = useState(false);
  const [memberOpen, setMemberOpen] = useState(false);
  const [selectedUser, setSelectedUser] = useState<number>();
  const [form] = Form.useForm();
  const [error, setError] = useState("");
  const loadMembers = () => api<Member[]>(`/projects/${project.id}/members`).then(setMembers).catch(e => setError(errorText(e)));
  useEffect(() => {
    void loadMembers();
    if (canManage) api<User[]>("/users").then(setUsers).catch(e => setError(errorText(e)));
  }, [project.id, canManage]);
  const editCategory = (category: Category | "new") => {
    form.setFieldsValue(category === "new" ? { name: "", color: palette[categories.length % palette.length] } : category);
    setEditing(category);
  };
  return <div className="settings-page">
    {error && <Alert type="error" showIcon title={error} />}
    <ProjectStorageSettings key={project.id} projectId={project.id} canManage={canManage} onRefresh={onRefresh} />
    <section className="settings-section">
      <div className="section-toolbar"><div><h2>标注类别 <span>{categories.filter(c => !c.archived).length}</span></h2><p>每个类别的编号固定，导出时保持一致。</p></div>
        {canManage && <Button icon={<Plus size={15} />} onClick={() => editCategory("new")}>添加类别</Button>}</div>
      <div className="table-surface"><Table<Category> rowKey="id" dataSource={categories} pagination={false} size="small" columns={[
        { title: "类别编号", width: 110, dataIndex: "class_id", render: v => <span className="mono muted">{String(v).padStart(2, "0")}</span> },
        { title: "类别名称", render: (_, c) => <div className="category-name"><i style={{ background: c.color }} /><strong>{c.name}</strong></div> },
        { title: "状态", width: 150, render: (_, c) => <Tag bordered={false} color={c.archived ? "default" : "green"}>{c.archived ? "已停用" : "使用中"}</Tag> },
        { title: "操作", width: 160, render: (_, c) => canManage && <div className="button-group">
          <IconButton title={`编辑 ${c.name}`} onClick={() => editCategory(c)}><Pencil size={14} /></IconButton>
          <Switch checked={!c.archived} size="small" checkedChildren="启用" unCheckedChildren="停用" onChange={async value => {
            try { await api(`/projects/${project.id}/classes/${c.id}`, { method: "PATCH", body: JSON.stringify({ archived: !value }) }); onRefresh(); }
            catch (e) { message.error(errorText(e)); }
          }} />
          <IconButton title={`删除 ${c.name}`} danger onClick={() => modal.confirm({
            title: `删除类别“${c.name}”？`, content: "已被标注引用的类别无法删除，可以将它停用。", okText: "删除", cancelText: "取消", okButtonProps: { danger: true },
            onOk: async () => {
              try { await api(`/projects/${project.id}/classes/${c.id}`, { method: "DELETE" }); onRefresh(); }
              catch (e) { message.error(errorText(e)); throw e; }
            },
          })}><Trash2 size={14} /></IconButton>
        </div> },
      ]} locale={{ emptyText: "尚未添加类别" }} /></div>
    </section>
    <section className="settings-section">
      <div className="section-toolbar"><div><h2>项目成员 <span>{members.length}</span></h2><p>成员可以查看项目图片、标注并导出数据集。</p></div>
        {canManage && <Button icon={<UserPlus size={15} />} onClick={() => setMemberOpen(true)}>添加成员</Button>}</div>
      <div className="table-surface"><Table<Member> dataSource={members} rowKey="user_id" pagination={false} size="small" columns={[
        { title: "成员", render: (_, m) => <div className="inline-person"><Avatar size={29} style={{ background: "#e8eeeb", color: "#367c65" }}>{(m.display_name || m.username)[0]}</Avatar><strong>{m.display_name || m.username}</strong></div> },
        { title: "用户名", dataIndex: "username" },
        { title: "角色", width: 150, render: (_, m) => <Tag bordered={false} color={m.user_id === project.owner_id ? "green" : "default"}>{m.user_id === project.owner_id ? "项目负责人" : "项目成员"}</Tag> },
        { title: "操作", width: 100, render: (_, m) => canManage && m.user_id !== project.owner_id && <IconButton title={`移除 ${m.username}`} danger onClick={() => modal.confirm({
          title: `移除成员 ${m.display_name || m.username}？`, okText: "移除", cancelText: "取消",
          onOk: async () => {
            try { await api(`/projects/${project.id}/members/${m.user_id}`, { method: "DELETE" }); await loadMembers(); } catch (e) { message.error(errorText(e)); throw e; }
          },
        })}><Trash2 size={14} /></IconButton> },
      ]} /></div>
    </section>
    <Modal title={editing === "new" ? "添加类别" : "编辑类别"} open={!!editing} onCancel={() => setEditing(null)}
      okText="保存类别" cancelText="取消" confirmLoading={busy} onOk={() => form.submit()}>
      <Form form={form} layout="vertical" onFinish={async values => {
        setBusy(true);
        try {
          const isNew = editing === "new";
          await api(`/projects/${project.id}/classes${isNew ? "" : `/${(editing as Category).id}`}`, { method: isNew ? "POST" : "PATCH", body: JSON.stringify(values) });
          setEditing(null); onRefresh();
        } catch (e) { message.error(errorText(e)); } finally { setBusy(false); }
      }}>
        <Form.Item label="类别名称" name="name" rules={[{ required: true, whitespace: true, message: "请输入类别名称" }, { max: 100 }]}><Input placeholder="例如：person" maxLength={100} /></Form.Item>
        <Form.Item label="标注颜色" name="color"><ColorPicker /></Form.Item>
      </Form>
    </Modal>
    <Modal title="添加项目成员" open={memberOpen} onCancel={() => setMemberOpen(false)} okText="添加成员" cancelText="取消" okButtonProps={{ disabled: !selectedUser }}
      onOk={async () => {
        try { await post(`/projects/${project.id}/members`, { user_id: selectedUser }); setMemberOpen(false); setSelectedUser(undefined); await loadMembers(); }
        catch (e) { message.error(errorText(e)); }
      }}>
      <Select value={selectedUser} onChange={setSelectedUser} placeholder="选择团队账号" showSearch optionFilterProp="label" style={{ width: "100%", margin: "16px 0" }}
        options={users.filter(u => !members.some(m => m.user_id === u.id)).map(u => ({ value: u.id, label: `${u.display_name || u.username} (${u.username})` }))} />
    </Modal>
  </div>;
}
function ColorPicker({ value = palette[0], onChange }: { value?: string; onChange?: (color: string) => void }) {
  return <div className="color-picker">{palette.map(color => <button type="button" key={color} aria-label={`颜色 ${color}`}
    className={value === color ? "selected" : ""} style={{ background: color }} onClick={() => onChange?.(color)} />)}
    <input type="color" aria-label="自定义颜色" value={value} onChange={e => onChange?.(e.target.value)} /></div>;
}
