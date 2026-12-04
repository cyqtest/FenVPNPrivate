加载扩展请选择本目录下的子目录：

  系统 Chrome            →  extension\chrome     （chrome://extensions → 加载已解压的扩展程序）
  Chrome 同一浏览器第二个配置（如 ChromeGo） →  extension\chrome-b
  系统 Edge              →  extension\edge       （edge://extensions → 加载已解压的扩展程序）
  Edge 同一浏览器第二个配置 →  extension\edge-b

不要选择 extension 目录本身——manifest.json 在各子目录里，
选错会出现「清单文件缺失或不可读取」。
chrome 与 chrome-b 的扩展 ID 相同，同一个浏览器配置里只能加载其中一个；
每个浏览器实例各自导入自己的订阅，数据完全隔离。
