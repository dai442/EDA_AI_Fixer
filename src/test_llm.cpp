#include <iostream>
#include <string>
#include "httplib.h"
#include "json.hpp" // 引入刚刚下载的 JSON 库

using json = nlohmann::json;

int main() {
    // 1. 配置你的 API Key 和服务器地址
    std::string api_key = "API密钥"; 
    httplib::Client cli("https://api.deepseek.com");

    // 2. 组装发给大模型的 JSON 请求体
    json request_body = {
        {"model", "deepseek-flash"},
        {"messages", json::array({
            {{"role", "system"}, {"content", "你是一个EDA专家。"}},
            {{"role", "user"}, {"content", "我有个电阻的值是999K，我想改成10K，请直接告诉我改完后的那一小段JSON代码。"}}
        })}
    };

    // 3. 加上鉴权头
    httplib::Headers headers = {
        {"Authorization", "Bearer " + api_key}
    };

    std::cout << "正在呼叫大模型，请稍候..." << std::endl;

    // 4. 发送 POST 请求
    auto res = cli.Post("/chat/completions", headers, request_body.dump(), "application/json");

    // 5. 解析大模型的回复
    if (res && res->status == 200) {
        auto response_json = json::parse(res->body);
        // 提取大模型回复的文本
        std::string ai_reply = response_json["choices"][0]["message"]["content"];
        std::cout << "✅ 大模型回复：\n" << ai_reply << std::endl;
    } else {
        std::cerr << "❌ 请求失败！状态码: " << res->status << std::endl;
        if (res) std::cerr << res->body << std::endl;
    }

    return 0;
}