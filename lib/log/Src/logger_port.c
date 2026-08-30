#include "logger_port.h"

#include <limits.h>
#include <string.h>

/**
 * @brief 计算 RingBuffer 当前可用数据长度。
 *
 * @param[in] rb RingBuffer 控制对象。
 * @return 当前数据长度，单位为字节。
 */
static inline uint16_t logger_port_rb_available(const ring_buffer_t *rb)
{
    return ring_buffer_available(rb);
}

/**
 * @brief 初始化 Logger 端口及其内部 RingBuffer。
 *
 * @param[out] port 端口运行时对象。
 * @param[in] config 端口初始化配置。
 * @return 初始化状态。
 */
LoggerPortStatus_E LoggerPort_Init(LoggerPortType *port, const LoggerPortConfigType *config)
{
    if ((port == NULL) || (config == NULL) || (config->rb == NULL) || (config->buffer == NULL) ||
        (config->capacity < 2U))
    {
        return LOGGER_PORT_ERR_PARAM;
    }

    ring_buffer_init(config->rb, config->buffer, config->capacity, 1U);

    port->rb = config->rb;
    port->overwrite = config->overwrite;
    port->tx_kick = config->tx_kick;
    port->tx_ctx = config->tx_ctx;
    port->initialized = true;

    return LOGGER_PORT_OK;
}

/**
 * @brief 向 Logger 端口写入一段完整数据。
 *
 * @param[in,out] port 已初始化的日志端口。
 * @param[in] data 待写入的数据。
 * @param[in] len 数据长度，单位为字节。
 * @param[out] written 实际写入长度，可为 NULL。
 * @return 写入状态。
 */
LoggerPortStatus_E LoggerPort_Write(LoggerPortType *port, const uint8_t *data, uint16_t len, uint16_t *written)
{
    uint16_t write_count;
    uint16_t accepted;

    if (written != NULL)
    {
        *written = 0U;
    }

    if ((port == NULL) || (data == NULL))
    {
        return LOGGER_PORT_ERR_NULL;
    }

    if (!port->initialized || (port->rb == NULL))
    {
        return LOGGER_PORT_ERR_NOT_INIT;
    }

    if (len == 0U)
    {
        return LOGGER_PORT_OK;
    }

    if (len > UINT16_MAX)
    {
        len = UINT16_MAX;
    }

    if (port->overwrite)
    {
        write_count = ring_buffer_push_array_overwrite(port->rb, data, len);
    }
    else
    {
        write_count = ring_buffer_push_array(port->rb, data, len);
    }

    accepted = write_count;

    if (written != NULL)
    {
        *written = accepted;
    }

    if ((accepted > 0U) && (port->tx_kick != NULL))
    {
        /*
         * 这里只负责发出“开始/继续发送”的通知，不等待底层发送完成。
         */
        port->tx_kick(port->tx_ctx);
    }

    if (accepted != len)
    {
        return LOGGER_PORT_ERR_FULL;
    }

    return LOGGER_PORT_OK;
}

/**
 * @brief 从 Logger 端口读取待发送数据。
 *
 * @param[in,out] port 已初始化的日志端口。
 * @param[out] data 接收数据的缓冲区。
 * @param[in] len 最大读取长度。
 * @return 实际读取字节数。
 */
uint16_t LoggerPort_Read(LoggerPortType *port, uint8_t *data, uint16_t len)
{
    if ((port == NULL) || (data == NULL) || (len == 0U))
    {
        return 0U;
    }

    if (!port->initialized || (port->rb == NULL))
    {
        return 0U;
    }

    if (len > UINT16_MAX)
    {
        len = UINT16_MAX;
    }

    return ring_buffer_pop_array(port->rb, data, (uint16_t)len);
}

/**
 * @brief 获取 Logger 端口当前待发送数据长度。
 *
 * @param[in] port 已初始化的日志端口。
 * @return 当前待发送字节数。
 */
uint16_t LoggerPort_Available(const LoggerPortType *port)
{
    if ((port == NULL) || !port->initialized || (port->rb == NULL))
    {
        return 0U;
    }

    return logger_port_rb_available(port->rb);
}

/**
 * @brief 判断 Logger 端口是否为空。
 *
 * @param[in] port 已初始化的日志端口。
 * @return true 表示为空，false 表示存在待发送数据。
 */
bool LoggerPort_IsEmpty(const LoggerPortType *port)
{
    return LoggerPort_Available(port) == 0U;
}
