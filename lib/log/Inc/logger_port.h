#ifndef LOGGER_PORT_H
#define LOGGER_PORT_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "ring_buffer.h"

/**
 * @brief Logger 端口操作状态。
 */
typedef enum
{
    LOGGER_PORT_OK = 0,
    LOGGER_PORT_ERR_NULL,
    LOGGER_PORT_ERR_NOT_INIT,
    LOGGER_PORT_ERR_PARAM,
    LOGGER_PORT_ERR_FULL
} LoggerPortStatus_E;

/**
 * @brief 日志发送唤醒回调函数。
 *
 * @details
 * 该回调只负责通知底层发送机制“有新的日志数据可发送”，不得在
 * Logger 调用路径中执行长时间阻塞操作。
 *
 * 裸机项目可以在此处置位发送标志或开启 TX 中断；
 * RTOS 项目可以在此处通知发送任务。
 *
 * @param[in] ctx 用户自定义上下文指针。
 */
typedef void (*LoggerPortTxKick_Func)(void *ctx);

/**
 * @brief 日志端口配置。
 *
 * @details
 * 配置结构采用扁平形式，应用层只需要准备一块存储区、一个 RingBuffer
 * 控制对象以及一个底层发送唤醒函数即可。RingBuffer 的初始化由
 * LoggerPort_Init() 内部完成
 */
typedef struct
{
    ring_buffer_t* rb;              /**< 该通道专属的环形缓冲区实例 */
    uint8_t* buffer;                /* 数组 */
    uint16_t capacity;              /* 元素个数(容量) */
    uint16_t element_size;          /* 单个元素大小（字节） */

    bool overwrite;                 /** 是否采用覆盖旧日志的模式，为 true 时新日志优先 */
    LoggerPortTxKick_Func tx_kick;  /** 有新数据进入缓冲区后的发送唤醒回调，可为 NULL。 */
    void *tx_ctx;                   /** 传递给 tx_kick 的用户上下文。 */
} LoggerPortConfigType;

/**
 * @brief 日志端口运行时对象。
 */
typedef struct
{
    ring_buffer_t *rb;              /** RingBuffer 控制对象。 */
    
    bool overwrite;                 /** 是否采用覆盖旧日志的模式。 */
    LoggerPortTxKick_Func tx_kick;  /** 发送唤醒回调。 */
    void *tx_ctx;                   /** 发送唤醒回调上下文。 */
    bool initialized;               /** 端口是否已经完成初始化。 */
} LoggerPortType;

/**
 * @brief 初始化 Logger 端口。
 *
 * @details
 * 该函数会在内部完成 RingBuffer 初始化，并保存底层发送通知接口。
 * 应用层不需要单独调用 RingBuffer 初始化 API。
 *
 * @param[out] port 端口运行时对象。
 * @param[in]  config 端口初始化配置。
 * @return 初始化状态。
 */
LoggerPortStatus_E LoggerPort_Init(LoggerPortType *port, const LoggerPortConfigType *config);

/**
 * @brief 向日志端口写入一段完整数据。
 *
 * @details
 * 该函数只负责将数据放入缓冲区，并在写入成功后触发 tx_kick。
 * tx_kick 不负责等待数据发送完成。
 *
 * @param[in,out] port 已初始化的日志端口。
 * @param[in] data 待写入的数据。
 * @param[in] len 数据长度，单位为字节。
 * @param[out] written 实际写入长度，可为 NULL。
 * @return 写入状态。
 */
LoggerPortStatus_E LoggerPort_Write(LoggerPortType *port, const uint8_t *data, uint16_t len, uint16_t *written);

/**
 * @brief 从日志端口取出一段待发送数据。
 *
 * @details
 * 该函数供底层 Transport 使用。Logger Core 不直接调用底层外设发送接口，
 * 而是由 Transport 在合适的执行上下文中调用本函数读取数据。
 *
 * @param[in,out] port 已初始化的日志端口。
 * @param[out] data 接收数据的缓冲区。
 * @param[in] len 最多读取的字节数。
 * @return 实际读取的字节数。
 */
uint16_t LoggerPort_Read(LoggerPortType *port, uint8_t *data, uint16_t len);

/**
 * @brief 获取日志端口当前待发送数据长度。
 *
 * @param[in] port 已初始化的日志端口。
 * @return 当前缓冲区中的数据字节数。
 */
uint16_t LoggerPort_Available(const LoggerPortType *port);

/**
 * @brief 判断日志端口是否为空。
 *
 * @param[in] port 已初始化的日志端口。
 * @return true 表示没有待发送数据，false 表示存在待发送数据。
 */
bool LoggerPort_IsEmpty(const LoggerPortType *port);

#ifdef __cplusplus
}
#endif

#endif /* LOGGER_PORT_H */
