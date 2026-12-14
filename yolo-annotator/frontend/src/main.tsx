import React from "react";
import ReactDOM from "react-dom/client";
import { ConfigProvider, App as AntApp } from "antd";
import zhCN from "antd/locale/zh_CN";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider locale={zhCN} theme={{
      token: { colorPrimary: "#157f66", colorInfo: "#157f66", colorSuccess: "#157f66",
        colorText: "#242b31", colorTextSecondary: "#7a838d", colorBorder: "#e2e6ea",
        borderRadius: 6, fontSize: 13, controlHeight: 36,
        fontFamily: "'PingFang SC', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif" },
      components: { Button: { primaryShadow: "none" }, Table: { headerBg: "#f8f9fa" },
        Tabs: { titleFontSize: 13 }, Modal: { titleFontSize: 17 } },
    }}>
      <AntApp><BrowserRouter><App /></BrowserRouter></AntApp>
    </ConfigProvider>
  </React.StrictMode>,
);
