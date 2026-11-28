cmake_minimum_required(VERSION 3.24)
project(NovelFactory LANGUAGES CXX RC)

set(NF_JSON_INCLUDE_DIR "" CACHE PATH "Directory containing nlohmann/json.hpp")
if(NF_JSON_INCLUDE_DIR)
    if(NOT EXISTS "${NF_JSON_INCLUDE_DIR}/nlohmann/json.hpp")
        message(FATAL_ERROR "NF_JSON_INCLUDE_DIR must contain nlohmann/json.hpp")
    endif()
    add_library(nf_json_headers INTERFACE)
    target_include_directories(nf_json_headers SYSTEM INTERFACE "${NF_JSON_INCLUDE_DIR}")
    add_library(nlohmann_json::nlohmann_json ALIAS nf_json_headers)
else()
    find_package(nlohmann_json 3.12 CONFIG QUIET)
    if(NOT TARGET nlohmann_json::nlohmann_json)
        include(FetchContent)
        set(JSON_BuildTests OFF)
        FetchContent_Declare(nlohmann_json
            URL https://github.com/nlohmann/json/releases/download/v3.12.0/json.tar.xz
            URL_HASH SHA256=42f6e95cad6ec532fd372391373363b62a14af6d771056dbfc86160e6dfff7aa
            DOWNLOAD_EXTRACT_TIMESTAMP TRUE
        )
        FetchContent_MakeAvailable(nlohmann_json)
    endif()
endif()

set(NF_WEBVIEW2_SDK_DIR "" CACHE PATH "Root of the Microsoft.Web.WebView2 Win32 SDK package")
if(NOT NF_WEBVIEW2_SDK_DIR)
    set(NF_WEBVIEW2_SDK_DIR "${CMAKE_BINARY_DIR}/_deps/webview2")
    if(NOT EXISTS "${NF_WEBVIEW2_SDK_DIR}/build/native/include/WebView2.h")
        set(nf_webview_package "${CMAKE_BINARY_DIR}/_deps/webview2-1.0.4370.26.zip")
        file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/_deps")
        file(DOWNLOAD
            "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4370.26/microsoft.web.webview2.1.0.4370.26.nupkg"
            "${nf_webview_package}"
            EXPECTED_HASH SHA256=1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4
            TLS_VERIFY ON
        )
        file(ARCHIVE_EXTRACT INPUT "${nf_webview_package}" DESTINATION "${NF_WEBVIEW2_SDK_DIR}")
    endif()
endif()
if(CMAKE_SYSTEM_PROCESSOR MATCHES "[Aa][Rr][Mm]64")
    set(nf_webview_arch arm64)
elseif(CMAKE_SIZEOF_VOID_P EQUAL 8)
    set(nf_webview_arch x64)
else()
    set(nf_webview_arch x86)
endif()
set(nf_webview_loader "${NF_WEBVIEW2_SDK_DIR}/build/native/${nf_webview_arch}/WebView2Loader.dll")

set(NF_LAYOUT_DIR "${CMAKE_CURRENT_SOURCE_DIR}/ui" CACHE PATH "Reviewed NovelFactory interface sources")
set(nf_layout_files prototype.html world.css desk.css panels.css atlas-view.css world-data.js world-library.js
    world-canvas.js atlas-inspector.js panels.js desk.js world.js desktop-host.js live-atlas.js live-library.js live-pages.js)
list(TRANSFORM nf_layout_files PREPEND "${NF_LAYOUT_DIR}/")
list(APPEND nf_layout_files "${CMAKE_CURRENT_SOURCE_DIR}/../src/novel_factory/interfaces/library.html")
foreach(nf_layout_file IN LISTS nf_layout_files)
    if(NOT EXISTS "${nf_layout_file}")
        message(FATAL_ERROR "Missing reviewed interface file ${nf_layout_file}. Set NF_LAYOUT_DIR to a complete interface source directory.")
    endif()
endforeach()

add_executable(NovelFactory WIN32
    src/webview_main.cpp
    src/backend.cpp
    src/world_view.cpp
    resources.rc
)

target_compile_features(NovelFactory PRIVATE cxx_std_20)
set_target_properties(NovelFactory PROPERTIES CXX_EXTENSIONS OFF)
target_compile_definitions(NovelFactory PRIVATE
    UNICODE _UNICODE NOMINMAX WINVER=0x0A00 _WIN32_WINNT=0x0A00
)
target_include_directories(NovelFactory PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
target_include_directories(NovelFactory SYSTEM PRIVATE "${NF_WEBVIEW2_SDK_DIR}/build/native/include")
set_source_files_properties(resources.rc PROPERTIES
    OBJECT_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/novelfactory.manifest;${CMAKE_CURRENT_SOURCE_DIR}/assets/novelfactory.ico;${CMAKE_CURRENT_SOURCE_DIR}/assets/world-atmosphere.png"
)
target_link_libraries(NovelFactory PRIVATE
    nlohmann_json::nlohmann_json
    d2d1 dwrite winhttp comctl32 dwmapi ole32 shell32 windowscodecs uuid
)

if(MINGW)
    target_link_options(NovelFactory PRIVATE -municode -static -static-libgcc -static-libstdc++)
elseif(MSVC)
    target_compile_options(NovelFactory PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/utf-8>)
    target_link_options(NovelFactory PRIVATE /MANIFEST:NO)
endif()

install(TARGETS NovelFactory RUNTIME DESTINATION .)
add_custom_target(nf_desktop_ui ALL
    COMMAND ${CMAKE_COMMAND} -E make_directory "$<TARGET_FILE_DIR:NovelFactory>/ui"
    COMMAND ${CMAKE_COMMAND} -E copy_if_different ${nf_layout_files} "$<TARGET_FILE_DIR:NovelFactory>/ui"
    COMMAND ${CMAKE_COMMAND} -E copy_if_different "${nf_webview_loader}" "$<TARGET_FILE_DIR:NovelFactory>"
    DEPENDS ${nf_layout_files} "${nf_webview_loader}"
    VERBATIM
)
add_dependencies(NovelFactory nf_desktop_ui)
install(FILES "${nf_webview_loader}" DESTINATION .)
install(FILES ${nf_layout_files} DESTINATION ui)

option(NF_BUILD_NATIVE_RENDERER "Build the Direct2D comparison executable" OFF)
if(NF_BUILD_NATIVE_RENDERER)
    add_executable(NovelFactoryDirect2D WIN32 src/main.cpp src/backend.cpp src/world_view.cpp resources.rc)
    target_compile_features(NovelFactoryDirect2D PRIVATE cxx_std_20)
    target_compile_definitions(NovelFactoryDirect2D PRIVATE UNICODE _UNICODE NOMINMAX WINVER=0x0A00 _WIN32_WINNT=0x0A00)
    target_include_directories(NovelFactoryDirect2D PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
    target_link_libraries(NovelFactoryDirect2D PRIVATE nlohmann_json::nlohmann_json
        d2d1 dwrite winhttp comctl32 dwmapi ole32 shell32 windowscodecs uuid)
    if(MINGW)
        target_link_options(NovelFactoryDirect2D PRIVATE -municode -static -static-libgcc -static-libstdc++)
    elseif(MSVC)
        target_compile_options(NovelFactoryDirect2D PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/utf-8>)
        target_link_options(NovelFactoryDirect2D PRIVATE /MANIFEST:NO)
    endif()
endif()
