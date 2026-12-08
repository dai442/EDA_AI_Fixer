#include <iostream>
#include <fstream>
#include <string>
#include <vector>
#include <cstdlib>
#include <cstdio>
#include <stdexcept>
#include "httplib.h"
#include "json.hpp"

using json = nlohmann::json;

// ==========================================
// 辅助函数：执行外部命令
// ==========================================
std::string exec_cmd(const char* cmd) {
    char buffer[128];
    std::string result = "";
    // 注意：这里使用的是 popen（在 WSL/Linux 环境下）
    FILE* pipe = popen(cmd, "r"); 
    if (!pipe) throw std::runtime_error("popen() failed!");
    while (fgets(buffer, sizeof(buffer), pipe) != NULL) {
        result += buffer;
    }
    pclose(pipe);
    return result;
}

int main() {
    // 1. 准备双路径和 API Key
    // Linux 路径（给 C++ 读写文件用）
    std::string linux_path = "/mnt/d/jialichuang/lixiangongcheng/test_fix/sch/Schematic1/P1.esch2";
    // Windows 路径（给官方 CLI 校验器用）
    std::string windows_path = "D:\\jialichuang\\lixiangongcheng\\test_fix\\sch\\Schematic1\\P1.esch2";
    
    //std::string api_key = "API密钥";
    const char* api_key_env = std::getenv("DEEPSEEK_API_KEY");
    if (api_key_env == nullptr || *api_key_env == '\0') {
        std::cerr << "未设置环境变量 DEEPSEEK_API_KEY" << std::endl;
        return 1;
    }
    std::string api_key = api_key_env; 

    // 2. 读取 EDA 底层文件
    std::ifstream file(linux_path);
    if (!file.is_open()) {
        std::cerr << "❌ 读取文件失败！请检查 Linux 路径是否正确。" << std::endl;
        return -1;
    }
    std::string content((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    file.close();

    // 3. 构造发给大模型的 Prompt（单引号嵌套防报错）
    std::string prompt = "这是一个嘉立创 EDA 的原理图 JSON 片段。\n"
                         "其中 'value':'999K' 是错误的，请帮我直接输出修改为 '10K' 后的完整 JSON 行。\n"
                         "原文本片段如下：\n"
                         "{\"key\":\"Value\",\"value\":\"999K\"}"; 

    httplib::Client cli("https://api.deepseek.com");
    json request_body = {
        {"model", "deepseek-chat"},
        {"messages", json::array({
            {{"role", "system"}, {"content", "你是一个EDA硬件专家，严格输出JSON格式代码，不要说废话。"}},
            {{"role", "user"}, {"content", prompt}}
        })}
    };
    httplib::Headers headers = { {"Authorization", "Bearer " + api_key} };

    std::cout << "🤖 正在呼叫大模型分析图纸..." << std::endl;
    auto res = cli.Post("/chat/completions", headers, request_body.dump(), "application/json");

    if (!res || res->status != 200) {
        std::cerr << "❌ 请求大模型失败！状态码: " << res->status << std::endl;
        return -1;
    }

    // 4. 解析大模型的回复
    auto response_json = json::parse(res->body);
    std::string ai_reply = response_json["choices"][0]["message"]["content"];
    std::cout << "🧠 AI 给出的修改建议：\n" << ai_reply << "\n" << std::endl;

    // 5. 自动替换：把原来的 999K 替换成 10K
    size_t pos = content.find("999K");
    if (pos != std::string::npos) {
        content.replace(pos, 4, "10K"); // 替换 4 个字符
        std::cout << "✍️ 正在将修改写回硬件图纸文件..." << std::endl;
        
        std::ofstream out_file(linux_path);
        out_file << content;
        out_file.close();
        std::cout << "✅ 文件写入成功！" << std::endl;
    } else {
        std::cout << "⚠️ 没在文件中找到 999K，可能已经被改过了。" << std::endl;
    }

    // 6. 终极校验（WSL 跨系统调用 Windows EXE）
    // 6. 终极校验（WSL 跨系统调用 Windows EXE）
    std::cout << "🔍 正在调用嘉立创官方 CLI 进行校验..." << std::endl;

    // 直接使用 WSL 挂载的 Windows 盘符路径，去掉 powershell 的包装
    std::string cli_cmd = "/mnt/d/Users/23012/AppData/Local/Programs/lceda-pro/lceda-pro.exe format validate --file \"" + windows_path + "\"";

    // 执行命令
    std::string validate_result = exec_cmd(cli_cmd.c_str());

    // 7. 判断校验结果
    if (validate_result.find("\"ok\":true") != std::string::npos) {
        std::cout << "🎉 校验通过！文件完美无瑕，Agent 修复成功！" << std::endl;
    } else {
        std::cout << "❌ 校验失败，文件可能损坏，请回滚备份！" << std::endl;
        std::cout << "详细报错：" << validate_result << std::endl;
    }
    // std::cout << "🔍 正在调用嘉立创官方 CLI 进行校验..." << std::endl;
    // // 关键：通过 powershell.exe 桥接调用 Windows 的 exe
    // std::string cli_cmd = "powershell.exe -Command \"& 'D:\\Users\\23012\\AppData\\Local\\Programs\\lceda-pro\\lceda-pro.exe' format validate --file '" + windows_path + "'\"";
    
    // std::string validate_result = exec_cmd(cli_cmd.c_str());
    
    // 7. 判断校验结果
    if (validate_result.find("\"ok\":true") != std::string::npos) {
        std::cout << "🎉 校验通过！文件完美无瑕，Agent 修复成功！" << std::endl;
    } else {
        std::cout << "❌ 校验失败，文件可能损坏，请回滚备份！" << std::endl;
        std::cout << "详细报错：" << validate_result << std::endl;
    }

    return 0;
}