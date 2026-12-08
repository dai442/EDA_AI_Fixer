#include <iostream>
#include "httplib.h"

int main() {
    httplib::Client cli("http://httpbin.org"); // 用一个免费的测试API
    
    std::cout << "正在发送 HTTP 请求..." << std::endl;
    auto res = cli.Get("/get");
    
    if (res && res->status == 200) {
        std::cout << "✅ 网络请求成功！服务器返回内容：\n" << res->body.substr(0, 100) << "..." << std::endl;
    } else {
        std::cerr << "❌ 网络请求失败！" << std::endl;
    }
    
    return 0;
}